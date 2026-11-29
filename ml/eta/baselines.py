"""ETA baseline evaluation B0/B1 (docs/06-ml.md#2--arrival-time-eta)."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from statistics import median

from ml.eta.features import b0_seconds, distance_band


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
        return distance_band(self.distance_km)

    @property
    def b0(self) -> float | None:
        return b0_seconds(self.distance_km, self.ground_speed_ms)


def b1_table(rows: list[EtaRow]) -> dict[tuple[str, str], float]:
    """Median target seconds by (airport, 25 km band), the B1 definition."""
    grouped: dict[tuple[str, str], list[float]] = defaultdict(list)
    for row in rows:
        grouped[(row.airport_icao, row.band)].append(row.target_seconds)
    return {key: median(values) for key, values in grouped.items()}


def b1_prediction(row: EtaRow, table: dict[tuple[str, str], float]) -> float | None:
    return table.get((row.airport_icao, row.band))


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


def evaluate(rows: list[EtaRow], holdout_start: datetime) -> dict[str, object]:
    """Time split, B0/B1 MAE overall and by band, with B1 learned only from train rows."""
    train = [row for row in rows if row.snapshot_time < holdout_start]
    test = [row for row in rows if row.snapshot_time >= holdout_start]
    table = b1_table(train)

    b0_pairs: list[tuple[float, float]] = []
    b1_pairs: list[tuple[float, float]] = []
    bands: dict[str, dict[str, object]] = {}
    for row in test:
        actual = row.target_seconds
        if row.b0 is not None:
            b0_pairs.append((row.b0, actual))
        predicted_b1 = b1_prediction(row, table)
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
