"""Archive → envelope round trip: a replayed batch normalises to exactly the original rows."""

from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq

from collector.archive import (
    FLIGHT_FIELDS,
    FLIGHTS_SCHEMA,
    STATE_FIELDS,
    STATES_SCHEMA,
    _flight_rows,
    _state_rows,
)
from ingest import replay
from ingest.normalize import Envelope, normalize

SNAPSHOT = 1795942800  # 2026-11-29 08:20:00 UTC


def vector(icao24: str, lon: float) -> list[Any]:
    return [icao24, "SWR283  ", "Switzerland", SNAPSHOT - 3, SNAPSHOT - 1, lon, 48.1, 10000.0,
            False, 230.0, 90.0, -1.0, None, 10100.0, "2331", False, 0, 4]  # fmt: skip


def states_envelope(batch_id: str, t: int, vectors: list[list[Any]]) -> dict[str, Any]:
    return {
        "batch_id": batch_id, "collector_id": "pi-daniel",
        "query": {"kind": "states_global", "extended": True},
        "requested_at": "2026-11-29T08:19:58Z", "http_status": 200, "credits_remaining": 3000,
        "response": {"time": t, "states": vectors},
    }  # fmt: skip


FLIGHTS = {
    "batch_id": "019ad0a0-0000-7000-8000-000000000003", "collector_id": "pi-daniel",
    "query": {"kind": "flights_all",
              "begin": "2026-11-28T00:00:00Z", "end": "2026-11-28T02:00:00Z"},
    "requested_at": "2026-11-29T06:00:01Z", "http_status": 200, "credits_remaining": None,
    "response": [{
        "icao24": "4b1805", "firstSeen": 1795830000, "estDepartureAirport": "LSZH",
        "lastSeen": 1795833600, "estArrivalAirport": "LOWW", "callsign": "SWR1  ",
        "estDepartureAirportHorizDistance": 900, "estDepartureAirportVertDistance": 20,
        "estArrivalAirportHorizDistance": 1200, "estArrivalAirportVertDistance": 30,
        "departureAirportCandidatesCount": 1, "arrivalAirportCandidatesCount": 2,
    }],
}  # fmt: skip


def test_field_lists_match_the_collector_archive() -> None:
    assert tuple(n for n, _ in STATE_FIELDS) == replay.STATE_FIELDS
    assert tuple(n for n, _ in FLIGHT_FIELDS) == replay.FLIGHT_FIELDS


def test_states_round_trip(tmp_path: Path) -> None:
    originals = [
        states_envelope("019ad0a0-0000-7000-8000-000000000001", SNAPSHOT,
                        [vector("4b1805", 16.5), vector("3c6444", 8.5)]),
        states_envelope("019ad0a0-0000-7000-8000-000000000002", SNAPSHOT + 90,
                        [vector("4b1805", 16.6)]),
        # The next hour: archives are read hour by hour.
        states_envelope("019ad0a0-0000-7000-8000-000000000004", SNAPSHOT + 3600,
                        [vector("4b1805", 17.0)]),
    ]  # fmt: skip
    rows = [r for env in originals for r in _state_rows(env)]
    path = tmp_path / "2026-11-29.parquet"
    pq.write_table(pa.Table.from_pylist(rows, schema=STATES_SCHEMA), path)

    replayed = {e["batch_id"]: e for e in replay.archive_envelopes(path)}
    assert set(replayed) == {e["batch_id"] for e in originals}
    for env in originals:
        again = Envelope.model_validate(replayed[env["batch_id"]])
        first = Envelope.model_validate(env)
        assert again.requested_at == first.requested_at
        assert again.credits_remaining == first.credits_remaining
        assert sorted(normalize(again).rows) == sorted(normalize(first).rows)
        assert normalize(again).snapshot_time == normalize(first).snapshot_time


def test_flights_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "2026-11-29.parquet"
    pq.write_table(pa.Table.from_pylist(_flight_rows(FLIGHTS), schema=FLIGHTS_SCHEMA), path)
    (env,) = replay.archive_envelopes(path)
    again, first = Envelope.model_validate(env), Envelope.model_validate(FLIGHTS)
    assert again.query == first.query
    assert normalize(again).rows == normalize(first).rows
