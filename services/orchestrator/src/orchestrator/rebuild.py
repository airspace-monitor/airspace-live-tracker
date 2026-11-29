"""`flights_rebuild` (docs/04-pipelines.md#idempotency-and-replays): re-sessionize a window.

Manual only. In one transaction, holding the sessionizer's lock:

1. Delete every flight whose `[first_seen, last_seen]` overlaps `[window_start, window_end)`
   (predictions cascade; events keep their row with `flight_id = NULL`).
2. Re-sessionize each aircraft's points over its own range: the window, widened to the first
   `first_seen` and last `last_seen` of its deleted flights. Ranges are per aircraft, so a flight
   of another aircraft that does not overlap the window is never duplicated. The point before the
   range is context (takeoff boundary, departure); an open flight of the aircraft that ended
   before the range is extended as the sessionizer would.
3. Close rebuilt flights that are stale against the watermark, or that have a later stored flight,
   then write and finalise exactly as `flights_sessionizer` does.

Points are streamed in `(icao24, snapshot_time)` order, so a day fits in memory. OpenSky labels
of deleted flights are gone until `flight_labels_merge` is re-run for their days.
"""

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from itertools import groupby

import psycopg
from dagster import Config, OpExecutionContext, job, op

from airspace_common.settings import JobsSettings
from orchestrator.flights import MAX_GAP, Flight, Point, Sessionizer
from orchestrator.job_runs import recorded_run
from orchestrator.sessionizer import (
    FLIGHT_COLS,
    LOCK_KEY,
    POINT_COLS,
    Qnh,
    _flight,
    _point,
    target_airports,
    watermark,
    write,
)

MAX_WINDOW = timedelta(days=7)
TICK = timedelta(microseconds=1)  # makes a deleted flight's last point part of its range


def aircraft_range(
    start: datetime, end: datetime, deleted: list[tuple[datetime, datetime]]
) -> tuple[datetime, datetime]:
    """`[lo, hi)` to re-sessionize for one aircraft: the window widened by its deleted flights."""
    lo = min([start, *(first for first, _ in deleted)])
    hi = max([end, *(last + TICK for _, last in deleted)])
    return lo, hi


def split_points(
    points: list[Point], lo: datetime, hi: datetime
) -> tuple[Point | None, list[Point]]:
    """The last point before `lo` (context) and the points in `[lo, hi)`."""
    context = None
    new = []
    for p in points:
        if p.t < lo:
            context = p
        elif p.t < hi:
            new.append(p)
    return context, new


def stream_points(
    conn: psycopg.Connection, start: datetime, end: datetime
) -> Iterator[tuple[str, list[Point]]]:
    with conn.cursor(name="rebuild_points") as cur:
        cur.itersize = 50_000
        cur.execute(
            f"SELECT icao24, {POINT_COLS} FROM raw.state_vectors"
            " WHERE snapshot_time >= %s AND snapshot_time < %s ORDER BY icao24, snapshot_time",
            (start, end),
        )
        for icao24, rows in groupby(cur, key=lambda r: r[0]):
            yield icao24, [_point(r[1:]) for r in rows]


def rebuild(
    conn: psycopg.Connection, start: datetime, end: datetime, now: datetime
) -> dict[str, int]:
    if not start < end <= start + MAX_WINDOW:
        raise ValueError(f"window must be non-empty and at most {MAX_WINDOW}")
    conn.execute("SELECT pg_advisory_xact_lock(%s)", (LOCK_KEY,))
    mark = watermark(conn, now)

    deleted: dict[str, list[tuple[datetime, datetime]]] = {}
    for icao24, first, last in conn.execute(
        "DELETE FROM core.flights WHERE first_seen < %s AND last_seen >= %s"
        " RETURNING icao24, first_seen, last_seen",
        (end, start),
    ).fetchall():
        deleted.setdefault(icao24, []).append((first, last))
    ranges = {a: aircraft_range(start, end, d) for a, d in deleted.items()}
    lo_all = min([start, *(r[0] for r in ranges.values())])
    hi_all = max([end, *(r[1] for r in ranges.values())])

    # Open flights that ended before an aircraft's range can be extended (finalised ones never).
    open_before = {
        f.icao24: f
        for f in map(
            _flight,
            conn.execute(
                f"SELECT {', '.join(FLIGHT_COLS)} FROM core.flights WHERE status = 'active'"
            ).fetchall(),
        )
    }

    engine = Sessionizer(target_airports(conn), Qnh(conn))
    changed: dict[uuid.UUID, Flight] = {}
    last_point: dict[str, Point] = {}
    for icao24, points in stream_points(conn, lo_all - MAX_GAP, hi_all):
        lo, hi = ranges.get(icao24, (start, end))
        context, new = split_points(points, lo, hi)
        if not new:
            continue
        stored = open_before.get(icao24)
        if stored is not None and stored.last_seen >= lo:
            stored = None
        for f in engine.feed(icao24, stored, context, new):
            changed[f.flight_id] = f
        last_point[icao24] = new[-1]

    still_open = [f for f in changed.values() if f.status == "active"]
    later = later_flights(conn, still_open)
    for f in still_open:
        if f.last_seen < mark - MAX_GAP or f.flight_id in later:
            engine.close(f, last_point[f.icao24])

    written = write(conn, changed.values())
    cur = conn.execute(
        "UPDATE core.flights SET finalized = true, updated_at = now()"
        " WHERE status <> 'active' AND NOT finalized AND last_seen < %s",
        (mark,),
    )
    return {
        "deleted": sum(len(d) for d in deleted.values()),
        "written": written,
        "finalized": cur.rowcount,
    }


def later_flights(conn: psycopg.Connection, flights: list[Flight]) -> set[uuid.UUID]:
    """The open rebuilt flights whose aircraft has a stored flight starting after them."""
    if not flights:
        return set()
    rows = conn.execute(
        "SELECT k.flight_id FROM unnest(%s::uuid[], %s::text[], %s::timestamptz[])"
        " AS k(flight_id, icao24, last_seen)"
        " WHERE EXISTS (SELECT 1 FROM core.flights f"
        "               WHERE f.icao24 = k.icao24 AND f.first_seen > k.last_seen)",
        (
            [f.flight_id for f in flights],
            [f.icao24 for f in flights],
            [f.last_seen for f in flights],
        ),
    ).fetchall()
    return {r[0] for r in rows}


class RebuildWindow(Config):
    """The explicit `[window_start, window_end)` (ISO 8601 with a UTC offset), at most 7 days."""

    window_start: str
    window_end: str


@op
def flights_rebuild_op(context: OpExecutionContext, config: RebuildWindow) -> None:
    start = datetime.fromisoformat(config.window_start)
    end = datetime.fromisoformat(config.window_end)
    settings = JobsSettings()
    with recorded_run(settings, "flights_rebuild", start, end) as run:
        stats = rebuild(run.conn, start, end, datetime.now(UTC))
        run.rows_out = stats["written"]
    context.log.info(f"{stats}")


@job(description="Manual: delete and re-sessionize the flights of a window (at most 7 days).")
def flights_rebuild() -> None:
    flights_rebuild_op()
