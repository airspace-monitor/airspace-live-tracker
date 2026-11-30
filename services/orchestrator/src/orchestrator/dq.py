"""`dq_checks` (docs/04-pipelines.md#data-quality-checks): hourly data-quality results.

Every hour at :20 over the hour ending at the tick. Each check writes one `ops.dq_results` row
keyed by (check, `checked_at` = window end), so a rerun replaces the same rows. Every `fail`
also inserts a `dq_fail` event; its key holds `checked_at`, so a rerun never duplicates it.
`flight_lists_loaded` runs only in the window that contains 19:00 UTC.

In eco mode (`ops.carbon_mode`, MK.6) the schedule runs every 3 h instead, at 01:20, 04:20, …,
19:20, 22:20 UTC, over the 3 h ending at the tick, so the 19:20 run still sees 19:00. Back in
normal mode, a run starts where the last successful one ended (at most 3 h back), so no hour goes
unchecked. If the mode cannot be read the schedule runs hourly.
"""

import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, time, timedelta
from typing import Any

import psycopg
from dagster import (
    Config,
    DefaultScheduleStatus,
    OpExecutionContext,
    RunRequest,
    ScheduleEvaluationContext,
    SkipReason,
    job,
    op,
    schedule,
)
from psycopg.types.json import Jsonb

from airspace_common.settings import JobsSettings
from orchestrator.gaps import CADENCE_S, slot_of
from orchestrator.job_runs import recorded_run

WINDOW = timedelta(hours=1)
FLIGHT_LISTS_AT = time(19, 0)
FLIGHT_LIST_WINDOWS = 12
RESET_LOOKBACK = timedelta(hours=48)
RESET_PERIOD = timedelta(hours=24)


@dataclass(frozen=True)
class Result:
    check: str
    status: str
    value: float | None
    threshold: float | None
    details: dict[str, Any] = field(default_factory=dict)


def grade(
    check: str,
    value: float | None,
    warn: float | None = None,
    fail: float | None = None,
    below: bool = False,
    details: dict[str, Any] | None = None,
) -> Result:
    """`pass`, `warn` or `fail` for a value against its thresholds. A value is bad when it is
    above a threshold, or below it with `below`. `threshold` is the one reached, else the warn
    threshold (or the fail threshold for fail-only checks). A missing value passes."""

    def crosses(limit: float | None) -> bool:
        if value is None or limit is None:
            return False
        return value < limit if below else value > limit

    status = "fail" if crosses(fail) else "warn" if crosses(warn) else "pass"
    threshold = fail if status == "fail" or warn is None else warn
    return Result(check, status, value, threshold, details or {})


def window_slots(start: datetime, end: datetime) -> list[datetime]:
    """The 90 s grid slots from the one holding `start` up to the one holding `end` (excluded):
    40 for any hour. A request made at the window start belongs to a slot that began just
    before it, and still counts."""
    step = timedelta(seconds=CADENCE_S)
    slot, last = slot_of(start), slot_of(end)
    slots = []
    while slot < last:
        slots.append(slot)
        slot += step
    return slots


def slot_coverage(ok_requests: Sequence[datetime], start: datetime, end: datetime) -> Result:
    slots = window_slots(start, end)
    ok = {slot_of(t) for t in ok_requests} & set(slots)
    share = len(ok) / len(slots) if slots else None
    return grade(
        "slot_coverage",
        share,
        warn=0.95,
        fail=0.80,
        below=True,
        details={"slots": len(slots), "ok": len(ok)},
    )


def snapshot_gap(
    snapshots: Sequence[datetime], last_before: datetime | None, start: datetime, end: datetime
) -> Result:
    """The largest gap between consecutive snapshots, counting from the last one before the
    window (or the window start) and up to the window end."""
    times = [last_before or start, *sorted(snapshots), end]
    gap = max((b - a).total_seconds() for a, b in zip(times, times[1:], strict=False))
    return grade("snapshot_gap", gap, warn=120, fail=300)


def project_credits(
    history: Sequence[tuple[datetime, int]], start: datetime, end: datetime
) -> tuple[float | None, dict[str, Any]]:
    """Credits left at the next reset if the window's spending rate holds. `history` is
    (requested_at, credits_remaining) in time order over the 48 h before `end`. The reset is the
    last time the count jumped up, plus whole days until it is after `end`."""
    if not history:
        return None, {"reason": "no credit readings"}
    reset_at = None
    for (_, before), (t, after) in zip(history, history[1:], strict=False):
        if after > before:
            reset_at = t
    if reset_at is None:
        return None, {"reason": "no reset seen in the last 48 h"}
    while reset_at <= end:
        reset_at += RESET_PERIOD
    in_window = [(t, c) for t, c in history if t >= start]
    spent = sum(
        max(before - after, 0)
        for (_, before), (_, after) in zip(in_window, in_window[1:], strict=False)
    )
    hours_left = (reset_at - end).total_seconds() / 3600
    # The rate over the time the window's readings span (n readings make n - 1 intervals).
    span_h = (in_window[-1][0] - in_window[0][0]).total_seconds() / 3600 if in_window else 0
    if span_h <= 0:
        return None, {"reason": "not enough credit readings in the window"}
    left = history[-1][1] - spent / span_h * hours_left
    return left, {
        "credits_now": history[-1][1],
        "spent_last_hour": spent,
        "next_reset": reset_at.isoformat(),
    }


def flight_lists_day(start: datetime, end: datetime) -> datetime | None:
    """The day whose flight lists are checked in this window: yesterday, when the window
    contains 19:00 UTC of a day."""
    day = start.astimezone(UTC).date()
    while (at := datetime.combine(day, FLIGHT_LISTS_AT, UTC)) < end:
        if at >= start:
            return datetime.combine(day - timedelta(days=1), time(), UTC)
        day += timedelta(days=1)
    return None


def percentile(values: Sequence[float], q: float) -> float | None:
    """Linear-interpolated percentile (Postgres `percentile_cont`)."""
    if not values:
        return None
    s = sorted(values)
    pos = q * (len(s) - 1)
    lo, hi = math.floor(pos), math.ceil(pos)
    return s[lo] + (s[hi] - s[lo]) * (pos - lo)


OK_STATES = "query_kind = 'states_global' AND http_status = 200"

RAW_SQL = """
SELECT count(*),
       count(*) FILTER (WHERE lat IS NULL OR lon IS NULL),
       count(*) FILTER (WHERE baro_altitude_m < -500 OR baro_altitude_m > 20000
                          OR velocity_ms > 400),
       percentile_cont(0.5) WITHIN GROUP (ORDER BY extract(epoch FROM snapshot_time - last_contact))
FROM raw.state_vectors WHERE snapshot_time >= %s AND snapshot_time < %s
"""


def run_checks(conn: psycopg.Connection, start: datetime, end: datetime) -> list[Result]:
    batches = conn.execute(
        f"SELECT requested_at, snapshot_time, late_seconds, n_states FROM ops.ingest_batches"
        f" WHERE {OK_STATES} AND requested_at >= %s AND requested_at < %s ORDER BY snapshot_time",
        (start, end),
    ).fetchall()
    last_before = conn.execute(
        f"SELECT max(snapshot_time) FROM ops.ingest_batches WHERE {OK_STATES}"
        " AND snapshot_time < %s AND snapshot_time >= %s",
        (start, start - WINDOW),
    ).fetchone()
    snapshots = [b[1] for b in batches if start <= b[1] < end]
    results = [
        slot_coverage([b[0] for b in batches], start, end),
        snapshot_gap(snapshots, last_before[0] if last_before else None, start, end),
        grade("ingest_lag", percentile([b[2] for b in batches], 0.95), warn=30),
    ]

    latest = max(batches, key=lambda b: b[1], default=None)
    n_states = latest[3] if latest else None
    results.append(
        Result(
            "aircraft_count_range",
            "pass" if n_states is not None and 3000 <= n_states <= 20000 else "fail",
            n_states,
            3000 if n_states is None or n_states < 3000 else 20000,
            {"snapshot_time": latest[1].isoformat()} if latest else {"reason": "no snapshot"},
        )
    )

    total, no_pos, out_of_bounds, staleness = conn.execute(RAW_SQL, (start, end)).fetchone()  # type: ignore[misc]
    results += [
        grade(
            "null_position_rate",
            no_pos / total if total else None,
            warn=0.10,
            details={"rows": total},
        ),
        grade(
            "physical_bounds",
            out_of_bounds / total if total else None,
            warn=0.005,
            details={"rows": total, "out_of_bounds": out_of_bounds},
        ),
        grade("staleness", staleness, warn=30),
    ]

    history = conn.execute(
        "SELECT requested_at, credits_remaining FROM ops.ingest_batches"
        " WHERE query_kind = 'states_global' AND credits_remaining IS NOT NULL"
        " AND requested_at >= %s AND requested_at < %s ORDER BY requested_at",
        (end - RESET_LOOKBACK, end),
    ).fetchall()
    left, details = project_credits(history, start, end)
    results.append(grade("credits_remaining", left, warn=0, below=True, details=details))

    day = flight_lists_day(start, end)
    if day is not None:
        row = conn.execute(
            "SELECT count(DISTINCT window_start) FROM ops.ingest_batches"
            " WHERE query_kind = 'flights_all' AND http_status = 200"
            " AND window_start >= %s AND window_start < %s",
            (day, day + timedelta(days=1)),
        ).fetchone()
        loaded = row[0] if row else 0
        results.append(
            Result(
                "flight_lists_loaded",
                "pass" if loaded >= FLIGHT_LIST_WINDOWS else "fail",
                loaded,
                FLIGHT_LIST_WINDOWS,
                {"day": day.date().isoformat()},
            )
        )
    return results


def store(conn: psycopg.Connection, checked_at: datetime, results: Sequence[Result]) -> None:
    for r in results:
        conn.execute(
            "INSERT INTO ops.dq_results (checked_at, check_name, status, value, threshold, details)"
            " VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (check_name, checked_at) DO UPDATE"
            " SET status = EXCLUDED.status, value = EXCLUDED.value,"
            " threshold = EXCLUDED.threshold, details = EXCLUDED.details",
            (checked_at, r.check, r.status, r.value, r.threshold, Jsonb(r.details)),
        )
        if r.status == "fail":
            key = f"dq_fail:{r.check}:{checked_at.strftime('%Y-%m-%dT%H:%M:%SZ')}"
            value = "no value" if r.value is None else f"{r.value:g}"
            conn.execute(
                "INSERT INTO core.events (dedupe_key, ts, kind, severity, title, payload)"
                " VALUES (%s, %s, 'dq_fail', 'warn', %s, %s) ON CONFLICT (dedupe_key) DO NOTHING",
                (
                    key,
                    checked_at,
                    f"Data check failed: {r.check} ({value}, limit {r.threshold})",
                    Jsonb(
                        {"check": r.check, "value": r.value, "threshold": r.threshold, **r.details}
                    ),
                ),
            )


class DqWindow(Config):
    """The explicit `[window_start, window_end)` (ISO 8601 with a UTC offset)."""

    window_start: str
    window_end: str


@op
def dq_checks_op(context: OpExecutionContext, config: DqWindow) -> None:
    start = datetime.fromisoformat(config.window_start)
    end = datetime.fromisoformat(config.window_end)
    settings = JobsSettings()
    with recorded_run(settings, "dq_checks", start, end) as run:
        results = run_checks(run.conn, start, end)
        store(run.conn, end, results)
        run.rows_out = len(results)
    context.log.info(", ".join(f"{r.check}={r.status}" for r in results))


@job(description="Hourly data-quality checks into ops.dq_results (fails become dq_fail events).")
def dq_checks() -> None:
    dq_checks_op()


ECO_EVERY_H = 3


def window_for_tick(tick: datetime) -> tuple[datetime, datetime]:
    return tick - WINDOW, tick


def scheduled_window(
    tick: datetime, mode: str, last_end: datetime | None = None
) -> tuple[datetime, datetime] | None:
    """The window a tick checks, or None when eco mode skips it. A normal tick starts where the
    last successful run ended (at most 3 h back), so leaving eco mode skips no hour."""
    if mode == "eco":
        if tick.hour % ECO_EVERY_H != 1:
            return None
        return tick - ECO_EVERY_H * WINDOW, tick
    start = tick - WINDOW
    if last_end is not None and tick - ECO_EVERY_H * WINDOW <= last_end < start:
        start = last_end
    return start, tick


def schedule_state(settings: JobsSettings, tick: datetime) -> tuple[str, datetime | None]:
    """The carbon-controller's mode and the end of the last successful run before `tick`.
    ('normal', None) when they cannot be read (fail safe: run hourly)."""
    try:
        with psycopg.connect(
            host=settings.jobs_db_host,
            user="jobs",
            dbname="airspace",
            password=settings.jobs_password.get_secret_value(),
            connect_timeout=5,
        ) as conn:
            mode = conn.execute(
                "SELECT mode FROM ops.carbon_mode ORDER BY since DESC LIMIT 1"
            ).fetchone()
            last = conn.execute(
                "SELECT max(window_end) FROM ops.job_runs"
                " WHERE job = 'dq_checks' AND status = 'ok' AND window_end < %s",
                (tick,),
            ).fetchone()
        return (str(mode[0]) if mode else "normal"), (last[0] if last else None)
    except Exception:
        return "normal", None


@schedule(
    job=dq_checks,
    cron_schedule="20 * * * *",
    execution_timezone="UTC",
    default_status=DefaultScheduleStatus.RUNNING,
)
def dq_checks_schedule(context: ScheduleEvaluationContext) -> RunRequest | SkipReason:
    tick = (context.scheduled_execution_time or datetime.now(UTC)).astimezone(UTC)
    span = scheduled_window(tick, *schedule_state(JobsSettings(), tick))
    if span is None:
        return SkipReason("eco mode: data-quality checks run every 3 h")
    start, end = span
    window = {"window_start": start.isoformat(), "window_end": end.isoformat()}
    return RunRequest(
        run_key=window["window_end"],
        run_config={"ops": {"dq_checks_op": {"config": window}}},
    )
