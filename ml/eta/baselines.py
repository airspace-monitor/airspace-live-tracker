"""ETA baseline evaluation B0/B1 (docs/06-ml.md#2--arrival-time-eta)."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from statistics import median

from ml.eta.features import b0_seconds, b1_band, distance_band


@dataclass(frozen=True)
class EtaRow:
    """One inbound snapshot with an observed touchdown label."""

    flight_id: str
    airport_icao: str
    snapshot_time: datetime
    arrived_at: datetime
    distance_km: float
    ground_speed_ms: float | None

    @property
    def target_seconds(self) -> float:
        return (self.arrived_at - self.snapshot_time).total_seconds()

    @property
    def band(self) -> str:
        """Coarse reporting band; not the B1 lookup key."""
        return distance_band(self.distance_km)

    @property
    def b1_band(self) -> int:
        """25 km B1 lookup bucket."""
        return b1_band(self.distance_km)

    @property
    def b0(self) -> float | None:
        return b0_seconds(self.distance_km, self.ground_speed_ms)


@dataclass(frozen=True)
class B1Baseline:
    """B1 medians by 25 km band, with an airport-wide fallback for unseen bands."""

    by_band: dict[tuple[str, int], float]
    by_airport: dict[str, float]

    def predict(self, row: EtaRow) -> float | None:
        band_value = self.by_band.get((row.airport_icao, row.b1_band))
        if band_value is not None:
            return band_value
        return self.by_airport.get(row.airport_icao)


def b1_baseline(rows: list[EtaRow]) -> B1Baseline:
    """Learn B1 from training rows only."""
    by_band: dict[tuple[str, int], list[float]] = defaultdict(list)
    by_airport: dict[str, list[float]] = defaultdict(list)
    for row in rows:
        by_band[(row.airport_icao, row.b1_band)].append(row.target_seconds)
        by_airport[row.airport_icao].append(row.target_seconds)
    return B1Baseline(
        by_band={key: median(values) for key, values in by_band.items()},
        by_airport={key: median(values) for key, values in by_airport.items()},
    )


def b1_table(rows: list[EtaRow]) -> dict[tuple[str, int], float]:
    """Compatibility view of the 25 km B1 table."""
    return b1_baseline(rows).by_band


def b1_prediction(row: EtaRow, table: B1Baseline) -> float | None:
    return table.predict(row)


def mae(pairs: list[tuple[float, float]]) -> float:
    if not pairs:
        raise ValueError("MAE needs at least one pair")
    return sum(abs(predicted - actual) for predicted, actual in pairs) / len(pairs)


def last_full_week(now: datetime) -> tuple[datetime, datetime]:
    """The previous Monday 00:00 UTC through this Monday 00:00 UTC."""
    current = now.astimezone(UTC)
    this_monday = (current - timedelta(days=current.weekday())).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    return this_monday - timedelta(days=7), this_monday


def evaluate(
    rows: list[EtaRow],
    holdout_start: datetime,
    holdout_end: datetime | None = None,
) -> dict[str, object]:
    """Whole-flight time split, B0/B1 MAE overall and by band.

    The test window is optional. When given, rows arriving after it are excluded and B1 is
    learned only from flights that arrived before the hold-out.
    """
    start = holdout_start.astimezone(UTC)
    end = None if holdout_end is None else holdout_end.astimezone(UTC)
    train = [row for row in rows if row.arrived_at.astimezone(UTC) < start]
    test = [
        row
        for row in rows
        if row.arrived_at.astimezone(UTC) >= start
        and (end is None or row.arrived_at.astimezone(UTC) < end)
    ]
    baseline = b1_baseline(train)

    b0_pairs: list[tuple[float, float]] = []
    b1_pairs: list[tuple[float, float]] = []
    bands: dict[str, dict[str, object]] = {}
    for row in test:
        actual = row.target_seconds
        if row.b0 is not None:
            b0_pairs.append((row.b0, actual))
        predicted_b1 = baseline.predict(row)
        if predicted_b1 is not None:
            b1_pairs.append((predicted_b1, actual))
            bucket = bands.setdefault(row.band, {"n": 0, "_b1": []})
            bucket["n"] = int(bucket["n"]) + 1
            bucket["_b1"].append((predicted_b1, actual))

    for bucket in bands.values():
        pairs = bucket.pop("_b1")
        bucket["b1_mae_min"] = mae(pairs) / 60 if pairs else None

    return {
        "train_rows": len(train),
        "test_rows": len(test),
        "b0_n": len(b0_pairs),
        "b1_n": len(b1_pairs),
        "b0_mae_min": mae(b0_pairs) / 60 if b0_pairs else None,
        "b1_mae_min": mae(b1_pairs) / 60 if b1_pairs else None,
        "bands": bands,
    }
