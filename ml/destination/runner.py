"""Evaluate destination rows from `evaluation.sql` and `airports.sql`."""

import argparse
import csv
import json
from datetime import UTC, datetime
from pathlib import Path

from ml.destination.evaluate import (
    Airport,
    DestinationCase,
    TrackPoint,
    accuracy,
)


def parse_time(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(UTC)


def load_airports(path: Path) -> list[Airport]:
    with path.open(newline="", encoding="utf-8") as handle:
        return [
            Airport(row["icao"], float(row["lat"]), float(row["lon"]), row["type"])
            for row in csv.DictReader(handle)
        ]


def load_cases(path: Path) -> list[DestinationCase]:
    grouped: dict[str, dict[str, object]] = {}
    with path.open(newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            if not row.get("lat") or not row.get("lon"):
                continue
            flight_id = row["flight_id"]
            case = grouped.setdefault(
                flight_id,
                {
                    "arr_icao": row["arr_icao"],
                    "first_seen": parse_time(row["first_seen"]),
                    "last_seen": parse_time(row["last_seen"]),
                    "points": [],
                    "predictions": {},
                },
            )
            case["points"].append(
                TrackPoint(
                    at=parse_time(row["at"]),
                    lat=float(row["lat"]),
                    lon=float(row["lon"]),
                    track_deg=float(row["true_track_deg"]) if row["true_track_deg"] else None,
                )
            )
            candidates = json.loads(row["candidates"]) if row["candidates"] else []
            case["predictions"][float(row["fraction"])] = tuple(
                candidate["icao"] for candidate in candidates
            )

    return [
        DestinationCase(
            flight_id=flight_id,
            arr_icao=str(case["arr_icao"]),
            first_seen=case["first_seen"],  # type: ignore[arg-type]
            last_seen=case["last_seen"],  # type: ignore[arg-type]
            points=tuple(case["points"]),  # type: ignore[arg-type]
            predictions=case["predictions"],  # type: ignore[arg-type]
        )
        for flight_id, case in grouped.items()
    ]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evaluation_csv", type=Path)
    parser.add_argument("airports_csv", type=Path)
    args = parser.parse_args()

    results = accuracy(load_cases(args.evaluation_csv), load_airports(args.airports_csv))
    print(
        json.dumps(
            [
                {
                    "fraction": result.fraction,
                    "n": result.n,
                    "top1": result.top1_rate,
                    "top3": result.top3_rate,
                    "baseline": result.baseline_rate,
                }
                for result in results
            ],
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
