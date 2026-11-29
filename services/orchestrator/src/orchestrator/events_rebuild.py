"""`events_rebuild` (docs/04-pipelines.md#idempotency-and-replays): re-run event detection.

Manual only. Runs the stream-worker's squawk and go-around detection (`stream.worker.detect`) over
every snapshot in `[window_start, window_end)`, in time order, and inserts the events with
`ON CONFLICT (dedupe_key) DO NOTHING`, so events already stored are kept and a rerun adds nothing.
It never moves the stream-worker's progress (`ops.stream_state`). Used after a stream-worker
outage longer than its live window (Q6) or after replaying raw data.
"""

from datetime import UTC, datetime, timedelta

import psycopg
from dagster import Config, OpExecutionContext, job, op
from psycopg.types.json import Jsonb

from airspace_common.settings import JobsSettings
from orchestrator.job_runs import recorded_run
from stream.store import INSERT_EVENT, PgStore
from stream.worker import detect

MAX_WINDOW = timedelta(days=7)


def rebuild_events(conn: psycopg.Connection, start: datetime, end: datetime) -> dict[str, int]:
    if not start < end <= start + MAX_WINDOW:
        raise ValueError(f"window must be non-empty and at most {MAX_WINDOW}")
    store = PgStore(conn)
    airports = store.target_airports()
    snapshots = [
        r[0]
        for r in conn.execute(
            "SELECT DISTINCT snapshot_time FROM raw.state_vectors"
            " WHERE snapshot_time >= %s AND snapshot_time < %s ORDER BY 1",
            (start, end),
        ).fetchall()
    ]
    detected = new = 0
    for t in snapshots:
        for e in detect(store, t, airports):
            detected += 1
            cur = conn.execute(
                INSERT_EVENT,
                (e.dedupe_key, e.ts, e.kind, e.severity, e.lon, e.lat, e.icao24, e.callsign,
                 e.airport_icao, e.h3_r4, e.title, Jsonb(e.payload)),
            )  # fmt: skip
            new += cur.rowcount
    return {"snapshots": len(snapshots), "detected": detected, "new": new}


class EventsWindow(Config):
    """The explicit `[window_start, window_end)` (ISO 8601 with a UTC offset), at most 7 days."""

    window_start: str
    window_end: str


@op
def events_rebuild_op(context: OpExecutionContext, config: EventsWindow) -> None:
    start = datetime.fromisoformat(config.window_start).astimezone(UTC)
    end = datetime.fromisoformat(config.window_end).astimezone(UTC)
    settings = JobsSettings()
    with recorded_run(settings, "events_rebuild", start, end) as run:
        stats = rebuild_events(run.conn, start, end)
        run.rows_out = stats["new"]
    context.log.info(f"{stats}")


@job(description="Manual: re-run squawk and go-around detection over a window (at most 7 days).")
def events_rebuild() -> None:
    events_rebuild_op()
