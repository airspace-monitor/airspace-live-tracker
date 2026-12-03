"""`anomaly_scoring` (docs/04-pipelines.md#anomaly_scoring and docs/06-ml.md#1).

The job scores the 15-minute bucket that just closed against `agg.baseline_h3_how`, writes only
flagged cells to `ml.anomalies`, clusters persistent cells by H3 neighbours and emits
`anomaly_start`/`anomaly_end` events. It never rescales catch-up history.
"""

from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from statistics import median

import h3
import psycopg
from dagster import (
    Config,
    DefaultScheduleStatus,
    OpExecutionContext,
    RunRequest,
    ScheduleEvaluationContext,
    job,
    op,
    schedule,
)
from psycopg.types.json import Jsonb

from airspace_common.settings import JobsSettings
from orchestrator.job_runs import recorded_run

BUCKET = timedelta(minutes=15)
STEP = timedelta(minutes=15)
MIN_SNAPSHOTS = 5
Z_THRESHOLD = 3.0
MIN_MAGNITUDE = 2.0
COLD_LOOKBACK = timedelta(days=7)
MODEL_VERSION = "anomaly@1"
EUROPE_BOX = (34.0, 72.0, -25.0, 45.0)

OBSERVED_SQL = """
SELECT t.h3_r4, t.n_obs::double precision / c.n_global_snapshots
FROM agg.traffic_h3_15m t
JOIN agg.coverage_15m c ON c.bucket = t.bucket
WHERE t.bucket = %s AND c.n_global_snapshots >= %s
"""

COVERAGE_SQL = "SELECT n_global_snapshots FROM agg.coverage_15m WHERE bucket = %s"

BASELINE_SQL = """
SELECT h3_r4, median_density, mad_density, n_weeks
FROM agg.baseline_h3_how
WHERE hour_of_week = %s
  AND (h3_r4 = ANY(%s) OR median_density >= %s)
"""

COLD_SQL = """
WITH buckets AS (
  SELECT bucket, n_global_snapshots,
         extract(isodow FROM bucket AT TIME ZONE 'UTC')::int AS dow
  FROM agg.coverage_15m
  WHERE bucket >= %(start)s AND bucket < %(bucket)s
    AND n_global_snapshots >= %(min)s
    AND extract(hour FROM bucket AT TIME ZONE 'UTC') = %(hour)s
),
cells AS (SELECT unnest(%(cells)s::bigint[]) AS h3_r4)
SELECT c.h3_r4, b.dow, coalesce(t.n_obs, 0)::double precision / b.n_global_snapshots
FROM cells c
CROSS JOIN buckets b
LEFT JOIN agg.traffic_h3_15m t ON t.bucket = b.bucket AND t.h3_r4 = c.h3_r4
"""

PREVIOUS_SQL = "SELECT h3_r4, direction, persistent, robust_z FROM ml.anomalies WHERE bucket = %s"

INSERT_ANOMALY = """
INSERT INTO ml.anomalies
  (bucket, h3_r4, observed, expected, robust_z, direction, persistent, baseline_kind, model_version)
VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
ON CONFLICT (bucket, h3_r4) DO UPDATE SET
  observed = excluded.observed, expected = excluded.expected, robust_z = excluded.robust_z,
  direction = excluded.direction, persistent = excluded.persistent,
  baseline_kind = excluded.baseline_kind, model_version = excluded.model_version
"""

INSERT_EVENT = """
INSERT INTO core.events
  (dedupe_key, ts, kind, severity, lon, lat, h3_r4, title, payload)
VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
ON CONFLICT (dedupe_key) DO NOTHING
"""


@dataclass(frozen=True, slots=True)
class Observed:
    h3_r4: int
    density: float


@dataclass(frozen=True, slots=True)
class Baseline:
    h3_r4: int
    median: float
    mad: float
    n_weeks: int
    kind: str


@dataclass(frozen=True, slots=True)
class Flagged:
    h3_r4: int
    observed: float
    expected: float
    z: float
    direction: str
    persistent: bool
    baseline_kind: str


@dataclass(frozen=True, slots=True)
class Cluster:
    anchor: int
    direction: str
    cells: tuple[int, ...]
    z: float


def robust_z(observed: float, median_density: float, mad_density: float) -> float:
    return (observed - median_density) / (1.4826 * mad_density + 0.05)


def should_flag(observed: float, expected: float, z: float) -> bool:
    return abs(z) >= Z_THRESHOLD and max(observed, expected) >= MIN_MAGNITUDE


def cold_start_baselines(
    densities: dict[int, list[float]], bucket: datetime
) -> dict[int, Baseline]:
    """Median/MAD of the same hour of day over the prior 7 days, split weekday/weekend."""
    result: dict[int, Baseline] = {}
    for h3_r4, values in densities.items():
        if not values:
            continue
        mid = median(values)
        mad = median(abs(value - mid) for value in values)
        result[h3_r4] = Baseline(h3_r4, mid, mad, 0, "cold_start")
    return result


def cluster_cells(flags: Iterable[Flagged]) -> list[Cluster]:
    """Connected components of persistent, same-direction H3 neighbours."""
    by_direction: dict[str, dict[int, Flagged]] = defaultdict(dict)
    for flag in flags:
        if flag.persistent:
            by_direction[flag.direction][flag.h3_r4] = flag

    clusters: list[Cluster] = []
    for direction, cells in by_direction.items():
        remaining = set(cells)
        while remaining:
            start = remaining.pop()
            component = {start}
            frontier = [start]
            while frontier:
                current = frontier.pop()
                for neighbour in h3.grid_disk(h3.int_to_str(current), 1):
                    value = h3.str_to_int(neighbour)
                    if value in remaining:
                        remaining.remove(value)
                        component.add(value)
                        frontier.append(value)
            anchor = max(component, key=lambda cell: abs(cells[cell].z))
            clusters.append(
                Cluster(
                    anchor=anchor,
                    direction=direction,
                    cells=tuple(sorted(component)),
                    z=cells[anchor].z,
                )
            )
    return clusters


def inside_europe(h3_r4: int) -> bool:
    lat, lon = h3.cell_to_latlng(h3.int_to_str(h3_r4))
    lat_min, lat_max, lon_min, lon_max = EUROPE_BOX
    return lat_min <= lat <= lat_max and lon_min <= lon <= lon_max


def _cold_start(
    conn: psycopg.Connection, bucket: datetime, cells: Sequence[int]
) -> dict[int, Baseline]:
    if not cells:
        return {}
    rows = conn.execute(
        COLD_SQL,
        {
            "start": bucket - COLD_LOOKBACK,
            "bucket": bucket,
            "min": MIN_SNAPSHOTS,
            "hour": bucket.hour,
            "cells": list(cells),
        },
    ).fetchall()
    # Keep weekday/weekend separate, exactly as the baseline definition says.
    split: dict[tuple[int, int], list[float]] = defaultdict(list)
    for h3_r4, dow, density in rows:
        is_weekend = 1 if int(dow) >= 6 else 0
        split[(int(h3_r4), is_weekend)].append(float(density))
    weekend = 1 if bucket.isoweekday() >= 6 else 0
    return cold_start_baselines(
        {cell: values for (cell, day_type), values in split.items() if day_type == weekend},
        bucket,
    )


def _events(
    conn: psycopg.Connection,
    bucket: datetime,
    current: list[Cluster],
    previous: list[Cluster],
    previous_flags: set[tuple[int, str]],
) -> int:
    new = 0

    def emit(kind: str, cluster: Cluster, suffix: str) -> None:
        nonlocal new
        if not inside_europe(cluster.anchor):
            return
        lat, lon = h3.cell_to_latlng(h3.int_to_str(cluster.anchor))
        direction = "busy" if cluster.direction == "high" else "quiet"
        title = f"Unusually {direction} near H3 {h3.int_to_str(cluster.anchor)} ({cluster.z:+.1f}σ)"
        if cluster.direction == "low":
            title += " (may be a receiver coverage gap)"
        key = f"{kind}:{cluster.direction}:{cluster.anchor}:{bucket.isoformat()}"
        cur = conn.execute(
            INSERT_EVENT,
            (
                f"{key}:{suffix}",
                bucket,
                kind,
                "warn",
                lon,
                lat,
                cluster.anchor,
                title,
                Jsonb(
                    {
                        "direction": cluster.direction,
                        "cells": len(cluster.cells),
                        "z": round(cluster.z, 2),
                    }
                ),
            ),
        )
        new += cur.rowcount

    for cluster in current:
        if all((cell, cluster.direction) not in previous_flags for cell in cluster.cells):
            emit("anomaly_start", cluster, "start")
    current_cells = {(cell, cluster.direction) for cluster in current for cell in cluster.cells}
    for cluster in previous:
        if all((cell, cluster.direction) not in current_cells for cell in cluster.cells):
            emit("anomaly_end", cluster, "end")
    return new


def score_bucket(conn: psycopg.Connection, bucket: datetime) -> tuple[int, int]:
    """Score one closed bucket; returns (flagged cells, new events)."""
    bucket = bucket.astimezone(UTC)
    coverage = conn.execute(COVERAGE_SQL, (bucket,)).fetchone()
    if coverage is None or int(coverage[0]) < MIN_SNAPSHOTS:
        return 0, 0

    observed_by_cell = {
        int(row[0]): float(row[1]) for row in conn.execute(OBSERVED_SQL, (bucket, MIN_SNAPSHOTS))
    }

    hour_of_week = (bucket.isoweekday() - 1) * 24 + bucket.hour
    baseline_rows = conn.execute(
        BASELINE_SQL, (hour_of_week, list(observed_by_cell), MIN_MAGNITUDE)
    ).fetchall()
    if not observed_by_cell and not baseline_rows:
        return 0, 0

    baselines = {
        int(row[0]): Baseline(
            int(row[0]), float(row[1]), float(row[2]), int(row[3]), "hour_of_week"
        )
        for row in baseline_rows
        if int(row[3]) >= 3
    }
    candidate_cells = set(observed_by_cell) | {int(row[0]) for row in baseline_rows}
    missing = [cell for cell in candidate_cells if cell not in baselines]
    baselines.update(_cold_start(conn, bucket, missing))

    previous_rows = conn.execute(PREVIOUS_SQL, (bucket - BUCKET,)).fetchall()
    previous = {(int(row[0]), str(row[1])) for row in previous_rows}
    previous_persistent = {(int(row[0]), str(row[1])) for row in previous_rows if row[2]}

    flagged: list[Flagged] = []
    for cell in sorted(candidate_cells):
        baseline = baselines.get(cell)
        if baseline is None:
            continue
        # D18: in a covered bucket, a cell with no traffic row has observed density 0.
        density = observed_by_cell.get(cell, 0.0)
        z = robust_z(density, baseline.median, baseline.mad)
        if not should_flag(density, baseline.median, z):
            continue
        direction = "high" if z > 0 else "low"
        flagged.append(
            Flagged(
                h3_r4=cell,
                observed=density,
                expected=baseline.median,
                z=z,
                direction=direction,
                persistent=(cell, direction) in previous,
                baseline_kind=baseline.kind,
            )
        )

    current_clusters = cluster_cells(flagged)
    previous_flagged = [
        Flagged(int(row[0]), 0.0, 0.0, float(row[3]), str(row[1]), True, "hour_of_week")
        for row in previous_rows
        if row[2]
    ]
    previous_clusters = cluster_cells(previous_flagged)

    with conn.transaction():
        conn.execute("DELETE FROM ml.anomalies WHERE bucket = %s", (bucket,))
        for row in flagged:
            conn.execute(
                INSERT_ANOMALY,
                (
                    bucket,
                    row.h3_r4,
                    row.observed,
                    row.expected,
                    row.z,
                    row.direction,
                    row.persistent,
                    row.baseline_kind,
                    MODEL_VERSION,
                ),
            )
        events = _events(conn, bucket, current_clusters, previous_clusters, previous_persistent)
    return len(flagged), events


class AnomalyWindow(Config):
    """The tick whose just-closed bucket is scored (ISO 8601 with a UTC offset)."""

    window_end: str
    window_start: str | None = None


def bucket_for_tick(tick: datetime) -> datetime:
    """The 15-minute bucket that ended at the floor of `tick`."""
    current = tick.astimezone(UTC)
    floored = current.replace(minute=(current.minute // 15) * 15, second=0, microsecond=0)
    return floored - BUCKET


@op
def anomaly_scoring_op(context: OpExecutionContext, config: AnomalyWindow) -> None:
    end = datetime.fromisoformat(config.window_end)
    start = (
        datetime.fromisoformat(config.window_start) if config.window_start else bucket_for_tick(end)
    )
    settings = JobsSettings()
    # refresh_continuous_aggregate cannot run inside a transaction.
    with recorded_run(settings, "anomaly_scoring", start, start + BUCKET, autocommit=True) as run:
        run.conn.execute(
            "CALL refresh_continuous_aggregate('agg.traffic_h3_15m', %s, %s)",
            (start, start + BUCKET),
        )
        flagged, events = score_bucket(run.conn, start)
        run.rows_out = flagged
    context.log.info(f"{flagged} flagged cells, {events} new anomaly events")


@job(description="Score the just-closed 15-minute bucket against the H3 hour-of-week baseline.")
def anomaly_scoring() -> None:
    anomaly_scoring_op()


@schedule(
    job=anomaly_scoring,
    cron_schedule="2-59/15 * * * *",
    execution_timezone="UTC",
    default_status=DefaultScheduleStatus.RUNNING,
)
def anomaly_scoring_schedule(context: ScheduleEvaluationContext) -> RunRequest:
    tick = (context.scheduled_execution_time or datetime.now(UTC)).astimezone(UTC)
    return RunRequest(
        run_key=tick.isoformat(),
        run_config={"ops": {"anomaly_scoring_op": {"config": {"window_end": tick.isoformat()}}}},
    )
