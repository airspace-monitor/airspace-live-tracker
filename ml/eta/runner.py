"""Evaluate the B0/B1 ETA baselines from the CSV produced by `ml/eta/dataset_features.sql`."""

import argparse
import csv
import json
from datetime import UTC, datetime
from pathlib import Path

from ml.eta.baselines import EtaRow, evaluate, last_full_week


def parse_time(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(UTC)


def load_rows(path: Path) -> list[EtaRow]:
    rows: list[EtaRow] = []
    with path.open(newline="", encoding="utf-8") as handle:
        for record in csv.DictReader(handle):
            speed = record.get("ground_speed_ms") or None
            rows.append(
                EtaRow(
                    flight_id=record["flight_id"],
                    airport_icao=record["airport_icao"],
                    snapshot_time=parse_time(record["snapshot_time"]),
                    arrived_at=parse_time(record["arrived_at"]),
                    distance_km=float(record["distance_km"]),
                    ground_speed_ms=float(speed) if speed else None,
                )
            )
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv", type=Path)
    parser.add_argument(
        "--holdout-start",
        help="ISO timestamp; default: the start of the last full UTC week",
    )
    parser.add_argument(
        "--holdout-end",
        help="ISO timestamp; default: the end of the last full UTC week",
    )
    args = parser.parse_args()
    rows = load_rows(args.csv)
    if args.holdout_start:
        start = parse_time(args.holdout_start)
        end = parse_time(args.holdout_end) if args.holdout_end else None
    else:
        start, end = last_full_week(datetime.now(UTC))
        if args.holdout_end:
            end = parse_time(args.holdout_end)
    print(json.dumps(evaluate(rows, start, end), indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
