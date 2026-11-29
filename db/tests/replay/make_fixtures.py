"""Writes the ingest.replay fixtures with the collector's own archive code:
`uv run python db/tests/replay/make_fixtures.py`. Used by infra/test-db.sh."""

from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from collector.archive import FLIGHTS_SCHEMA, STATES_SCHEMA, _flight_rows, _state_rows

HERE = Path(__file__).parent
T = 1795500000  # 2026-11-24 06:00:00 UTC


def vector(icao24: str, lon: float, t: int) -> list:
    return [icao24, "RPL1    ", "Austria", t - 2, t - 1, lon, 48.1, 9000.0, False, 220.0, 90.0,
            0.0, None, 9100.0, "1000", False, 0, 4]  # fmt: skip


def states(batch_id: str, t: int, vectors: list) -> dict:
    return {"batch_id": batch_id, "collector_id": "test-01",
            "query": {"kind": "states_global", "extended": True},
            "requested_at": "2026-11-24T05:59:59Z", "http_status": 200, "credits_remaining": 2000,
            "response": {"time": t, "states": vectors}}  # fmt: skip


envelopes = [
    states("019ab4d0-0000-7000-8000-0000000000a1", T,
           [vector("d00001", 16.5, T), vector("d00002", 17.0, T)]),
    states("019ab4d0-0000-7000-8000-0000000000a2", T + 90, [vector("d00001", 16.6, T + 90)]),
]  # fmt: skip
flights = {
    "batch_id": "019ab4d0-0000-7000-8000-0000000000a3", "collector_id": "test-01",
    "query": {"kind": "flights_all",
              "begin": "2026-11-23T00:00:00Z", "end": "2026-11-23T02:00:00Z"},
    "requested_at": "2026-11-24T06:00:01Z", "http_status": 200, "credits_remaining": None,
    "response": [{"icao24": "d00001", "firstSeen": T - 86400, "lastSeen": T - 82800,
                  "estDepartureAirport": "LOWW", "estArrivalAirport": "EDDF", "callsign": "RPL1"}],
}  # fmt: skip

rows = [r for e in envelopes for r in _state_rows(e)]
pq.write_table(pa.Table.from_pylist(rows, schema=STATES_SCHEMA), HERE / "states.parquet")
pq.write_table(
    pa.Table.from_pylist(_flight_rows(flights), schema=FLIGHTS_SCHEMA), HERE / "flights.parquet"
)
