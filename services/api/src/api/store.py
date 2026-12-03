"""Read-only database access for public-api, as role `app_reader`."""

from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any, Protocol

from psycopg_pool import ConnectionPool

from airspace_common.live import LIVE_WINDOW_SECONDS
from api.models import (
    AircraftDestination,
    AircraftDetail,
    AircraftEta,
    AirportInfo,
    AnomalyBucket,
    AnomalyCell,
    ArrivalFlight,
    Arrivals,
    BriefingRow,
    DestinationCandidate,
    EventRow,
    Snapshot,
    StateRow,
    Stats,
    TrackPoint,
)
from llm.chat import QueryResult

# minLon, minLat, maxLon, maxLat
Bbox = tuple[float, float, float, float]

# Shared by the snapshot and aircraft queries so the two can never drift apart.
# `pos_age_s` is computed from the row's own `snapshot_time`, so no parameter is needed.
_STATE_COLUMNS = """
       icao24, callsign, lon, lat, baro_altitude_m, velocity_ms, true_track_deg,
       vertical_rate_ms, on_ground, category, squawk,
       CASE WHEN time_position IS NULL THEN NULL
            ELSE extract(epoch FROM (snapshot_time - time_position))::int END AS pos_age_s"""

_STATES_SQL = f"""
SELECT {_STATE_COLUMNS}
FROM raw.state_vectors
WHERE snapshot_time = %s AND lat IS NOT NULL AND lon IS NOT NULL
"""

# Appended to `_STATES_SQL`; the bounding box never reaches SQL as text.
_BBOX_SQL = " AND lon >= %s AND lon <= %s AND lat >= %s AND lat <= %s"

_LATEST_LIVE_SQL = """
SELECT max(snapshot_time) FROM raw.state_vectors
WHERE snapshot_time >= now() - make_interval(secs => %s)
"""

_LATEST_ANY_SQL = "SELECT max(snapshot_time) FROM raw.state_vectors"

_SNAPSHOT_EXISTS_SQL = "SELECT 1 FROM raw.state_vectors WHERE snapshot_time = %s LIMIT 1"

# One round trip. app_reader may not read ops.ingest_batches directly, only the views.
# `airborne` repeats max() as a scalar subquery on purpose: joining `latest` instead
# (FROM raw.state_vectors v, latest) defeats TimescaleDB's runtime chunk exclusion, so the
# query scans every compressed chunk (~60 s at 85M rows). The scalar form touches one chunk.
_STATS_SQL = """
WITH latest AS (SELECT max(snapshot_time) AS t FROM raw.state_vectors),
airborne AS (
  SELECT count(*)::int AS n
  FROM raw.state_vectors
  WHERE snapshot_time = (SELECT max(snapshot_time) FROM raw.state_vectors)
    AND lat IS NOT NULL AND lon IS NOT NULL
),
online AS (
  SELECT count(DISTINCT collector_id)::int AS n FROM ops.v_ingest_batches
  WHERE http_status = 200 AND received_at > now() - interval '3 minutes'
),
today AS (
  SELECT coalesce(sum(n_inserted), 0)::bigint AS n FROM ops.v_ingest_batches
  WHERE received_at >= (date_trunc('day', now() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC')
),
worst_dq AS (
  SELECT status FROM (
    SELECT DISTINCT ON (check_name) check_name, status
    FROM ops.dq_results
    ORDER BY check_name, checked_at DESC
  ) latest_checks
  ORDER BY array_position(ARRAY['fail', 'warn', 'pass']::text[], status) NULLS LAST
  LIMIT 1
)
SELECT (SELECT t FROM latest), (SELECT n FROM airborne), (SELECT n FROM online),
       (SELECT n FROM today), (SELECT status FROM worst_dq)
"""

# LEFT JOINs, so the card works before ref.aircraft and core.flights have rows.
_AIRCRAFT_SQL = f"""
WITH state AS (
  SELECT snapshot_time, {_STATE_COLUMNS}
  FROM raw.state_vectors
  WHERE icao24 = %s AND snapshot_time >= now() - interval '30 minutes'
  ORDER BY snapshot_time DESC
  LIMIT 1
)
SELECT state.*, a.registration, a.typecode, a.operator, al.name,
       f.flight_id::text, f.first_seen, f.dep_icao, f.dep_source,
       d.predicted_at, d.method, d.candidates,
       e.airport_icao, e.eta_p10, e.eta_p50, e.eta_p90, e.model_version
FROM state
LEFT JOIN ref.aircraft a ON a.icao24 = state.icao24
LEFT JOIN ref.airlines al ON al.icao = upper(left(state.callsign, 3))
LEFT JOIN core.flights f ON f.icao24 = state.icao24 AND f.status = 'active'
LEFT JOIN LATERAL (
  SELECT predicted_at, method, candidates
  FROM ml.dest_predictions
  WHERE flight_id = f.flight_id
  ORDER BY predicted_at DESC
  LIMIT 1
) d ON true
LEFT JOIN LATERAL (
  SELECT airport_icao, eta_p10, eta_p50, eta_p90, model_version
  FROM ml.eta_predictions
  WHERE flight_id = f.flight_id
    AND predicted_at >= state.snapshot_time - interval '5 minutes'
  ORDER BY predicted_at DESC
  LIMIT 1
) e ON true
"""

_ARRIVALS_SQL = """
WITH latest_pred AS (
  SELECT DISTINCT ON (p.flight_id)
         p.flight_id, p.icao24, p.airport_icao, p.eta_p10, p.eta_p50, p.eta_p90,
         p.distance_km
  FROM ml.eta_predictions p
  WHERE p.airport_icao = %s
    AND p.predicted_at >= now() - interval '5 minutes'
  ORDER BY p.flight_id, p.predicted_at DESC
)
SELECT icao24, callsign, dep_icao, eta_p10, eta_p50, eta_p90,
       distance_km, arrived_at, vertical_rate_ms
FROM (
  SELECT p.icao24, f.callsign, f.dep_icao, p.eta_p10, p.eta_p50, p.eta_p90,
         p.distance_km, f.arrived_at, s.vertical_rate_ms
  FROM latest_pred p
  JOIN core.flights f ON f.flight_id = p.flight_id
  LEFT JOIN LATERAL (
    SELECT vertical_rate_ms
    FROM raw.state_vectors
    WHERE icao24 = p.icao24
      AND snapshot_time >= now() - interval '15 minutes'
    ORDER BY snapshot_time DESC
    LIMIT 1
  ) s ON true
  WHERE f.arrived_at IS NULL
  UNION ALL
  SELECT f.icao24, f.callsign, f.dep_icao, NULL::timestamptz, f.arrived_at, NULL::timestamptz,
         NULL::real, f.arrived_at, NULL::real
  FROM core.flights f
  WHERE f.arr_icao = %s
    AND f.arrived_at >= now() - interval '10 minutes'
) board
ORDER BY (arrived_at IS NOT NULL), eta_p50 NULLS LAST
"""

_AIRPORTS_LOOKUP_SQL = """
SELECT a.icao, a.name, a.iata, coalesce(c.name, a.country) AS country
FROM ref.airports a
LEFT JOIN ref.countries c ON c.iso_a2 = a.country
WHERE a.icao = ANY(%s)
"""

_LATEST_ANOMALY_BUCKET_SQL = "SELECT max(bucket) FROM ml.anomalies"
_ANOMALIES_SQL = """
SELECT h3_r4, observed, expected, robust_z, direction, persistent, baseline_kind
FROM ml.anomalies
WHERE bucket = %s
ORDER BY abs(robust_z) DESC, h3_r4
"""

# DISTINCT ON keeps one point per reported position, taking the freshest snapshot for it.
_TRACK_SQL = """
SELECT * FROM (
  SELECT DISTINCT ON (time_position)
         extract(epoch FROM time_position)::bigint AS unix_s, lon, lat, baro_altitude_m
  FROM raw.state_vectors
  WHERE icao24 = %s
    AND snapshot_time >= now() - make_interval(mins => %s)
    AND time_position IS NOT NULL AND lon IS NOT NULL AND lat IS NOT NULL
  ORDER BY time_position, snapshot_time DESC
) points
ORDER BY unix_s
"""


# Keyset paging: `(ts, event_id)` sorts exactly like the table's index, and the pair keeps
# the cursor stable while new events arrive between page loads.
_EVENTS_SQL = """
SELECT event_id, ts, kind, severity, title, icao24, airport_icao, lon, lat
FROM core.events
{cursor}
ORDER BY ts DESC, event_id DESC
LIMIT %s
"""

_EVENT_SQL = """
SELECT event_id, ts, kind, severity, title, icao24, airport_icao, lon, lat
FROM core.events WHERE event_id = %s
"""

_LATEST_BRIEFING_SQL = """
SELECT generated_at, window_end, model, content_md
FROM llm.briefings
WHERE number_check = 'pass'
ORDER BY window_end DESC
LIMIT 1
"""

_CHAT_COUNT_TODAY_SQL = """
SELECT count(*)::int
FROM llm.chat_log
WHERE asked_at >= (date_trunc('day', now() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC')
"""

_INSERT_CHAT_LOG_SQL = """
INSERT INTO llm.chat_log
  (asked_at, question, sql, row_count, answer_md, latency_ms, error, model)
VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
"""


class Store(Protocol):
    """The read surface public-api needs; tests replace it with a fake."""

    def snapshot(self, at: datetime | None = None, bbox: Bbox | None = None) -> Snapshot | None:
        """State vectors at `at`, or at the latest live snapshot when `at` is None."""
        ...

    def last_snapshot_time(self) -> datetime | None:
        """The newest `snapshot_time` of any age, for `/health`."""
        ...

    def stats(self) -> Stats: ...

    def aircraft(self, icao24: str) -> AircraftDetail | None: ...

    def arrivals(self, airport_icao: str) -> Arrivals: ...

    def anomalies(self, bucket: datetime | None) -> AnomalyBucket | None: ...

    def track(self, icao24: str, minutes: int) -> tuple[TrackPoint, ...]: ...

    def events(
        self, limit: int, before: tuple[datetime, int] | None = None
    ) -> tuple[EventRow, ...]:
        """Newest first; `before` is the `(ts, event_id)` cursor of the previous page."""
        ...

    def event(self, event_id: int) -> EventRow | None: ...

    def latest_briefing(self) -> BriefingRow | None: ...

    def chat_count_today(self) -> int: ...

    def log_chat(
        self,
        *,
        asked_at: datetime,
        question: str,
        sql: str | None,
        row_count: int | None,
        answer_md: str | None,
        latency_ms: int,
        error: str | None,
        model: str,
    ) -> None: ...

    def ping(self) -> None: ...


def _as_float(value: object) -> float | None:
    return None if value is None else float(value)  # type: ignore[arg-type]


def _as_int(value: object) -> int | None:
    return None if value is None else int(value)  # type: ignore[call-overload]


def _as_str(value: object) -> str | None:
    return None if value is None else str(value)


def _state_row(row: tuple[object, ...]) -> StateRow:
    """Build a `StateRow` from the 12 columns of `_STATE_COLUMNS`."""
    return StateRow(
        icao24=str(row[0]),
        callsign=_as_str(row[1]),
        lon=float(row[2]),  # type: ignore[arg-type]
        lat=float(row[3]),  # type: ignore[arg-type]
        alt_m=_as_float(row[4]),
        vel_ms=_as_float(row[5]),
        track_deg=_as_float(row[6]),
        vrate_ms=_as_float(row[7]),
        on_ground=None if row[8] is None else bool(row[8]),
        category=_as_int(row[9]),
        squawk=_as_str(row[10]),
        pos_age_s=_as_int(row[11]),
    )


def _event_row(row: tuple[object, ...]) -> EventRow:
    return EventRow(
        event_id=int(row[0]),  # type: ignore[call-overload]
        ts=row[1],  # type: ignore[arg-type]
        kind=str(row[2]),
        severity=str(row[3]),
        title=str(row[4]),
        icao24=_as_str(row[5]),
        airport_icao=_as_str(row[6]),
        lon=_as_float(row[7]),
        lat=_as_float(row[8]),
    )


class PgStore:
    """PostgreSQL/TimescaleDB implementation. One short read per request."""

    def __init__(self, dsn: str) -> None:
        self._pool = ConnectionPool(
            dsn, min_size=1, max_size=8, open=False, kwargs={"autocommit": True}
        )

    def open(self) -> None:
        self._pool.open()

    def close(self) -> None:
        self._pool.close()

    def ping(self) -> None:
        with self._pool.connection() as conn:
            conn.execute("SELECT 1")

    def last_snapshot_time(self) -> datetime | None:
        with self._pool.connection() as conn:
            row = conn.execute(_LATEST_ANY_SQL).fetchone()
        return None if row is None else row[0]

    def snapshot(self, at: datetime | None = None, bbox: Bbox | None = None) -> Snapshot | None:
        with self._pool.connection() as conn:
            snapshot_time = at
            if snapshot_time is None:
                latest = conn.execute(_LATEST_LIVE_SQL, (LIVE_WINDOW_SECONDS,)).fetchone()
                snapshot_time = None if latest is None else latest[0]
            if snapshot_time is None:
                return None
            sql = _STATES_SQL
            params: list[object] = [snapshot_time]
            if bbox is not None:
                min_lon, min_lat, max_lon, max_lat = bbox
                sql += _BBOX_SQL
                params += [min_lon, max_lon, min_lat, max_lat]
            rows = conn.execute(sql, params).fetchall()
            # An explicit `t` must name a real snapshot, even one without positioned rows.
            empty = not rows and at is not None
            if empty and conn.execute(_SNAPSHOT_EXISTS_SQL, (snapshot_time,)).fetchone() is None:
                return None
        return Snapshot(snapshot_time, tuple(_state_row(row) for row in rows))

    def stats(self) -> Stats:
        with self._pool.connection() as conn:
            row = conn.execute(_STATS_SQL).fetchone()
        assert row is not None  # a CTE-only query always returns exactly one row
        return Stats(
            aircraft_now=int(row[1]),  # type: ignore[call-overload]
            snapshot_time=row[0],
            collectors_online=int(row[2]),  # type: ignore[call-overload]
            rows_today=int(row[3]),  # type: ignore[call-overload]
            dq_status=_as_str(row[4]),
        )

    def _lookup_airports(self, conn: Any, icaos: Iterable[str | None]) -> dict[str, AirportInfo]:
        codes = sorted({code for code in icaos if code})
        if not codes:
            return {}
        rows = conn.execute(_AIRPORTS_LOOKUP_SQL, (codes,)).fetchall()
        return {
            str(row[0]): AirportInfo(
                icao=str(row[0]),
                name=str(row[1]),
                iata=_as_str(row[2]),
                country=_as_str(row[3]),
            )
            for row in rows
        }

    def aircraft(self, icao24: str) -> AircraftDetail | None:
        with self._pool.connection() as conn:
            row = conn.execute(_AIRCRAFT_SQL, (icao24,)).fetchone()
            if row is None:
                return None
            destination = None
            if row[21] is not None:
                destination = AircraftDestination(
                    predicted_at=row[21],
                    method=str(row[22]),
                    candidates=tuple(
                        DestinationCandidate(icao=str(candidate["icao"]), p=float(candidate["p"]))
                        for candidate in (row[23] or [])
                    ),
                )
            eta = None
            if row[24] is not None:
                eta = AircraftEta(
                    airport_icao=str(row[24]),
                    p10=row[25],
                    p50=row[26],
                    p90=row[27],
                    model_version=str(row[28]),
                )
            dep_icao = _as_str(row[19])
            airport_codes: list[str | None] = [dep_icao]
            if destination is not None:
                airport_codes.extend(c.icao for c in destination.candidates)
            if eta is not None:
                airport_codes.append(eta.airport_icao)
            airports = self._lookup_airports(conn, airport_codes)
        return AircraftDetail(
            snapshot_time=row[0],
            state=_state_row(row[1:13]),
            registration=_as_str(row[13]),
            typecode=_as_str(row[14]),
            operator=_as_str(row[15]),
            airline=_as_str(row[16]),
            flight_id=_as_str(row[17]),
            flight_first_seen=row[18],
            dep_icao=dep_icao,
            dep_source=_as_str(row[20]),
            destination=destination,
            eta=eta,
            airports=airports,
        )

    def arrivals(self, airport_icao: str) -> Arrivals:
        with self._pool.connection() as conn:
            rows = conn.execute(_ARRIVALS_SQL, (airport_icao, airport_icao)).fetchall()
            flights: list[ArrivalFlight] = []
            for row in rows:
                arrived_at = row[7]
                distance = row[6]
                phase = (
                    "landed"
                    if arrived_at is not None
                    else "approach"
                    if distance is not None and float(distance) <= 30
                    else "descent"
                    if row[8] is not None and float(row[8]) <= -2
                    else "cruise"
                )
                flights.append(
                    ArrivalFlight(
                        icao24=str(row[0]),
                        callsign=_as_str(row[1]),
                        dep_icao=_as_str(row[2]),
                        eta_p50=row[4],
                        eta_p10=row[3],
                        eta_p90=row[5],
                        distance_km=0.0 if distance is None else float(distance),
                        phase=phase,
                    )
                )
            airports = self._lookup_airports(
                conn, [airport_icao, *(flight.dep_icao for flight in flights)]
            )
        return Arrivals(
            airport_icao=airport_icao,
            generated_at=datetime.now(UTC),
            flights=tuple(flights),
            airports=airports,
        )

    def anomalies(self, bucket: datetime | None) -> AnomalyBucket | None:
        with self._pool.connection() as conn:
            if bucket is None:
                row = conn.execute(_LATEST_ANOMALY_BUCKET_SQL).fetchone()
                if row is None or row[0] is None:
                    return None
                bucket = row[0]
            rows = conn.execute(_ANOMALIES_SQL, (bucket,)).fetchall()
        if not rows:
            return None
        cold_count = sum(1 for row in rows if str(row[6]) == "cold_start")
        baseline_kind = "cold_start" if cold_count > len(rows) / 2 else "hour_of_week"
        return AnomalyBucket(
            bucket=bucket,
            baseline_kind=baseline_kind,
            cells=tuple(
                AnomalyCell(
                    h3=format(int(row[0]), "x").zfill(15),
                    observed=float(row[1]),
                    expected=float(row[2]),
                    z=float(row[3]),
                    direction=str(row[4]),
                    persistent=bool(row[5]),
                )
                for row in rows
            ),
        )

    def track(self, icao24: str, minutes: int) -> tuple[TrackPoint, ...]:
        with self._pool.connection() as conn:
            rows = conn.execute(_TRACK_SQL, (icao24, minutes)).fetchall()
        return tuple(
            TrackPoint(
                unix_s=int(row[0]),  # type: ignore[call-overload]
                lon=float(row[1]),  # type: ignore[arg-type]
                lat=float(row[2]),  # type: ignore[arg-type]
                alt_m=_as_float(row[3]),
            )
            for row in rows
        )

    def events(
        self, limit: int, before: tuple[datetime, int] | None = None
    ) -> tuple[EventRow, ...]:
        cursor = "" if before is None else "WHERE (ts, event_id) < (%s, %s)"
        params: list[object] = [] if before is None else [before[0], before[1]]
        params.append(limit)
        with self._pool.connection() as conn:
            rows = conn.execute(_EVENTS_SQL.format(cursor=cursor), params).fetchall()
        return tuple(_event_row(row) for row in rows)

    def event(self, event_id: int) -> EventRow | None:
        with self._pool.connection() as conn:
            row = conn.execute(_EVENT_SQL, (event_id,)).fetchone()
        return None if row is None else _event_row(row)

    def latest_briefing(self) -> BriefingRow | None:
        with self._pool.connection() as conn:
            row = conn.execute(_LATEST_BRIEFING_SQL).fetchone()
        if row is None:
            return None
        return BriefingRow(
            generated_at=row[0],  # type: ignore[arg-type]
            window_end=row[1],  # type: ignore[arg-type]
            model=str(row[2]),
            content_md=str(row[3]),
        )

    def chat_count_today(self) -> int:
        with self._pool.connection() as conn:
            row = conn.execute(_CHAT_COUNT_TODAY_SQL).fetchone()
        return 0 if row is None or row[0] is None else int(row[0])

    def log_chat(
        self,
        *,
        asked_at: datetime,
        question: str,
        sql: str | None,
        row_count: int | None,
        answer_md: str | None,
        latency_ms: int,
        error: str | None,
        model: str,
    ) -> None:
        with self._pool.connection() as conn:
            conn.execute(
                _INSERT_CHAT_LOG_SQL,
                (asked_at, question, sql, row_count, answer_md, latency_ms, error, model),
            )


class PgLlmRunner:
    """Dedicated `llm_readonly` connection pool for guarded text-to-SQL chat queries."""

    def __init__(self, dsn: str) -> None:
        self._pool = ConnectionPool(dsn, min_size=1, max_size=4, open=False)

    def open(self) -> None:
        self._pool.open()

    def close(self) -> None:
        self._pool.close()

    def run_readonly(self, wrapped_sql: str) -> QueryResult:
        with self._pool.connection() as conn, conn.transaction():
            conn.execute("SET TRANSACTION READ ONLY")
            conn.execute("SET LOCAL statement_timeout = '5s'")
            cur = conn.execute(wrapped_sql)
            cols = tuple(desc.name for desc in (cur.description or ()))
            rows = tuple(tuple(row) for row in cur.fetchall())
        return QueryResult(columns=cols, rows=rows)
