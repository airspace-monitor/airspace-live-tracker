"""`baseline_recompute` (docs/06-ml.md#1--unusual-traffic-anomaly-detection): `agg.baseline_h3_how`.

Daily at 02:00 over the 28 days before today. For each H3 r4 cell and hour of week (Monday 00:00
UTC = 0) it stores the median and MAD of 15-min traffic density, `n_obs / n_global_snapshots`.

- Only buckets with at least 5 global snapshots count; thinner ones are collector outages and
  are left out, not read as quiet traffic.
- In a counted bucket, a cell with no row in `agg.traffic_h3_15m` had no traffic: density 0
  (D18 in docs/11-tasks.md). So each (cell, hour of week) has one
  value per counted bucket of that hour, up to 4 buckets × 4 weeks = 16.
- `n_weeks` is the number of weeks in which the cell had traffic at that hour.
- Cells that never had traffic at an hour get no row for it.

The table is replaced in one transaction; a rebuild with under half the stored rows is refused.
"""

from collections import Counter
from collections.abc import Sequence
from datetime import UTC, datetime, time, timedelta
from statistics import median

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

from airspace_common.settings import JobsSettings
from orchestrator.job_runs import recorded_run
from orchestrator.ref_refresh import check_shrink

LOOKBACK = timedelta(days=28)
MIN_SNAPSHOTS = 5
BATCH = 50_000

HOW = (
    "((extract(isodow FROM {0} AT TIME ZONE 'UTC')::int - 1) * 24"
    " + extract(hour FROM {0} AT TIME ZONE 'UTC')::int)"
)

COVERED_SQL = f"""
SELECT {HOW.format("bucket")} AS how, count(*) FROM agg.coverage_15m
WHERE bucket >= %(start)s AND bucket < %(end)s AND n_global_snapshots >= %(min)s
GROUP BY 1
"""

# One row per (cell, hour of week) with the densities of the buckets where it had traffic and the
# days those buckets fall on (an hour of week occurs once per week, so distinct days = weeks).
DENSITIES_SQL = f"""
SELECT t.h3_r4, {HOW.format("t.bucket")} AS how,
       array_agg(t.n_obs::double precision / c.n_global_snapshots),
       count(DISTINCT (t.bucket AT TIME ZONE 'UTC')::date)
FROM agg.traffic_h3_15m t
JOIN agg.coverage_15m c ON c.bucket = t.bucket
WHERE t.bucket >= %(start)s AND t.bucket < %(end)s
  AND c.bucket >= %(start)s AND c.bucket < %(end)s AND c.n_global_snapshots >= %(min)s
GROUP BY 1, 2
"""


def robust_stats(densities: Sequence[float], n_buckets: int) -> tuple[float, float]:
    """Median and MAD of `densities` padded with zeros to `n_buckets` values."""
    values = list(densities) + [0.0] * (n_buckets - len(densities))
    mid = median(values)
    return mid, median(abs(v - mid) for v in values)


def recompute(conn: psycopg.Connection, start: datetime, end: datetime) -> int:
    """Replaces `agg.baseline_h3_how` with the window's baseline; returns the number of rows."""
    params = {"start": start, "end": end, "min": MIN_SNAPSHOTS}
    covered: Counter[int] = Counter(dict(conn.execute(COVERED_SQL, params).fetchall()))
    conn.execute(
        "CREATE TEMP TABLE stage_baseline ON COMMIT DROP AS SELECT h3_r4, hour_of_week,"
        " median_density, mad_density, n_weeks FROM agg.baseline_h3_how WITH NO DATA"
    )
    staged = 0
    with conn.cursor(name="baseline_densities") as src:
        src.itersize = BATCH
        src.execute(DENSITIES_SQL, params)
        while rows := src.fetchmany(BATCH):
            with conn.cursor() as dst, dst.copy("COPY stage_baseline FROM STDIN") as copy:
                for h3_r4, how, densities, n_weeks in rows:
                    mid, mad = robust_stats(densities, covered[how])
                    copy.write_row((h3_r4, how, mid, mad, n_weeks))
            staged += len(rows)
    current = conn.execute("SELECT count(*) FROM agg.baseline_h3_how").fetchone()[0]  # type: ignore[index]
    check_shrink("agg.baseline_h3_how", current, staged)
    conn.execute("DELETE FROM agg.baseline_h3_how")
    conn.execute(
        "INSERT INTO agg.baseline_h3_how"
        " (h3_r4, hour_of_week, median_density, mad_density, n_weeks, computed_at)"
        " SELECT h3_r4, hour_of_week, median_density, mad_density, n_weeks, now()"
        " FROM stage_baseline"
    )
    return staged


class BaselineWindow(Config):
    """The explicit `[window_start, window_end)` of buckets (ISO 8601 with a UTC offset)."""

    window_start: str
    window_end: str


@op
def baseline_recompute_op(context: OpExecutionContext, config: BaselineWindow) -> None:
    start = datetime.fromisoformat(config.window_start)
    end = datetime.fromisoformat(config.window_end)
    settings = JobsSettings()
    with recorded_run(settings, "baseline_recompute", start, end) as run:
        run.rows_out = recompute(run.conn, start, end)
    context.log.info(f"{run.rows_out} baseline rows")


@job(description="Recompute the per-cell, hour-of-week traffic baseline over the last 28 days.")
def baseline_recompute() -> None:
    baseline_recompute_op()


def window_for_tick(tick: datetime) -> tuple[datetime, datetime]:
    """The 28 days before the tick's UTC day."""
    end = datetime.combine(tick.astimezone(UTC).date(), time(), UTC)
    return end - LOOKBACK, end


@schedule(
    job=baseline_recompute,
    cron_schedule="0 2 * * *",
    execution_timezone="UTC",
    default_status=DefaultScheduleStatus.RUNNING,
)
def baseline_recompute_schedule(context: ScheduleEvaluationContext) -> RunRequest:
    tick = context.scheduled_execution_time or datetime.now(UTC)
    start, end = window_for_tick(tick)
    window = {"window_start": start.isoformat(), "window_end": end.isoformat()}
    return RunRequest(
        run_key=window["window_end"],
        run_config={"ops": {"baseline_recompute_op": {"config": window}}},
    )
