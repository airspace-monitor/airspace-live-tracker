"""`python -m ingest.replay FILE...`: restore raw rows from the collector's Parquet archives.

docs/04-pipelines.md#idempotency-and-replays (D20). After a restore the database knows every
batch (`ops.ingest_batches` is in the backup) but has no raw rows, so re-POSTing to ingest-api
would only answer "duplicate". This command runs where `ingest_writer` connects (the ingest-api
pod) and stores each archived batch the way ingest-api does (same validation and normalisation),
except that:

- rows are inserted for known batches too (`ON CONFLICT DO NOTHING`, so a rerun adds nothing);
- a batch row is added only if missing, and nothing is pushed to the live stream.

Archives are `archive/states/YYYY-MM-DD.parquet` and `archive/flights/YYYY-MM-DD.parquet`
(collector/src/collector/archive.py). States are read one hour at a time and turned back into
one envelope per batch, so a day fits in the pod's memory.
"""

import argparse
import sys
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Any

import psycopg
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from airspace_common.settings import IngestSettings
from ingest.normalize import Envelope, FlightsQuery, normalize
from ingest.store import insert_rows

# OpenSky's state-vector order, as the collector archives it (collector.archive.STATE_FIELDS).
STATE_FIELDS = (
    "icao24", "callsign", "origin_country", "time_position", "last_contact", "longitude",
    "latitude", "baro_altitude", "on_ground", "velocity", "true_track", "vertical_rate",
    "sensors", "geo_altitude", "squawk", "spi", "position_source", "category",
)  # fmt: skip
FLIGHT_FIELDS = (
    "icao24", "firstSeen", "estDepartureAirport", "lastSeen", "estArrivalAirport", "callsign",
    "estDepartureAirportHorizDistance", "estDepartureAirportVertDistance",
    "estArrivalAirportHorizDistance", "estArrivalAirportVertDistance",
    "departureAirportCandidatesCount", "arrivalAirportCandidatesCount",
)  # fmt: skip

BATCH_INSERT_IF_MISSING = """
INSERT INTO ops.ingest_batches (
  batch_id, collector_id, query_kind, requested_at, snapshot_time, window_start, window_end,
  http_status, credits_remaining, n_states, n_inserted, n_rejected
) VALUES (%s, %s, %s, %s, %s, %s, %s, 200, %s, %s, %s, %s)
ON CONFLICT (batch_id) DO NOTHING
"""


@dataclass
class Totals:
    batches: int = 0
    new_batches: int = 0
    rows: int = 0
    inserted: int = 0
    rejected: int = 0


def _envelope(batch: dict[str, Any], query: dict[str, Any], response: Any) -> dict[str, Any]:
    return {
        "batch_id": batch["batch_id"],
        "collector_id": batch["collector_id"],
        "query": query,
        "requested_at": batch["requested_at"],
        "http_status": 200,
        "credits_remaining": batch["credits_remaining"],
        "response": response,
    }


def state_envelope(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """One `states_global` envelope from one batch's archived rows."""
    first = rows[0]
    states = [[r[f] for f in STATE_FIELDS] for r in rows]
    response = {"time": int(first["snapshot_time"].timestamp()), "states": states}
    return _envelope(first, {"kind": "states_global"}, response)


def flight_envelope(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """One `flights_all` envelope from one batch's archived rows."""
    first = rows[0]
    query = {
        "kind": "flights_all",
        "begin": first["window_begin"],
        "end": first["window_end"],
    }
    return _envelope(first, query, [{f: r[f] for f in FLIGHT_FIELDS} for r in rows])


def _by_batch(table: pa.Table) -> Iterator[list[dict[str, Any]]]:
    if table.num_rows == 0:
        return
    table = table.sort_by("batch_id")
    ids = table.column("batch_id")
    starts = [0]
    for i in range(1, table.num_rows):
        if ids[i] != ids[i - 1]:
            starts.append(i)
    starts.append(table.num_rows)
    for a, b in zip(starts, starts[1:], strict=False):
        yield table.slice(a, b - a).to_pylist()


def archive_envelopes(path: Path) -> Iterator[dict[str, Any]]:
    """The envelopes of one archive file, batch by batch (states hour by hour)."""
    names = pq.read_schema(path).names
    if "window_begin" in names:
        for rows in _by_batch(pq.read_table(path)):
            yield flight_envelope(rows)
        return
    times = pq.read_table(path, columns=["snapshot_time"]).column("snapshot_time")
    if len(times) == 0:
        return
    lo = pc.min(times).as_py().replace(minute=0, second=0, microsecond=0)
    hi = pc.max(times).as_py()
    hour = lo
    while hour <= hi:
        table = pq.read_table(
            path,
            filters=[
                ("snapshot_time", ">=", hour),
                ("snapshot_time", "<", hour + timedelta(hours=1)),
            ],
        )
        for rows in _by_batch(table):
            yield state_envelope(rows)
        hour += timedelta(hours=1)


def replay_envelope(conn: psycopg.Connection, raw: dict[str, Any], totals: Totals) -> None:
    envelope = Envelope.model_validate(raw)
    normalized = normalize(envelope)
    query = envelope.query
    flights = isinstance(query, FlightsQuery)
    with conn.transaction(), conn.cursor() as cur:
        inserted = insert_rows(cur, flights, normalized.rows)
        cur.execute(
            BATCH_INSERT_IF_MISSING,
            (
                envelope.batch_id,
                envelope.collector_id,
                query.kind,
                envelope.requested_at,
                normalized.snapshot_time,
                query.begin if flights else None,
                query.end if flights else None,
                envelope.credits_remaining,
                normalized.n_states,
                inserted,
                normalized.n_rejected,
            ),
        )
        totals.new_batches += cur.rowcount
    totals.batches += 1
    totals.rows += normalized.n_states
    totals.inserted += inserted
    totals.rejected += normalized.n_rejected


def replay(conninfo: str, paths: list[Path]) -> Totals:
    totals = Totals()
    with psycopg.connect(conninfo, autocommit=True) as conn:
        for path in paths:
            before = Totals(**vars(totals))
            for raw in archive_envelopes(path):
                replay_envelope(conn, raw, totals)
            batches, new = totals.batches - before.batches, totals.new_batches - before.new_batches
            inserted, rows = totals.inserted - before.inserted, totals.rows - before.rows
            print(
                f"{path.name}: {batches} batches ({new} new), {inserted} of {rows} rows inserted",
                flush=True,
            )
    return totals


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="python -m ingest.replay", description=__doc__.split("\n")[0]
    )
    parser.add_argument("files", nargs="+", type=Path, help="archive Parquet files")
    args = parser.parse_args(argv)
    conninfo = IngestSettings().database_url.get_secret_value()
    t = replay(conninfo, args.files)
    print(
        f"total: {t.batches} batches ({t.new_batches} new), {t.inserted} of {t.rows} rows"
        f" inserted, {t.rejected} rejected"
    )


if __name__ == "__main__":
    main(sys.argv[1:])
