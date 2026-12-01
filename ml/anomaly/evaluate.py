"""Synthetic-injection evaluation helpers for anomaly detection v1 (M4.4)."""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True, slots=True)
class Flag:
    h3_r4: int
    bucket: datetime
    direction: str


@dataclass(frozen=True, slots=True)
class Injection:
    h3_r4: int
    bucket: datetime
    direction: str


def precision_recall(
    predicted: Iterable[Flag], injected: Iterable[Injection]
) -> tuple[float, float]:
    """Precision and recall of flagged cells against injected cell/time truth."""
    predicted_keys = {(flag.h3_r4, flag.bucket, flag.direction) for flag in predicted}
    truth = {(item.h3_r4, item.bucket, item.direction) for item in injected}
    if not predicted_keys:
        return 0.0, 0.0
    true_positive = len(predicted_keys & truth)
    precision = true_positive / len(predicted_keys)
    recall = 0.0 if not truth else true_positive / len(truth)
    return precision, recall


def events_per_day(event_times: Sequence[datetime], window_days: int) -> float:
    if window_days <= 0:
        raise ValueError("window_days must be positive")
    return len(event_times) / window_days


def synthetic_injections(
    cells: Sequence[int], buckets: Sequence[datetime], *, direction: str = "high"
) -> list[Injection]:
    """One injection per cell/bucket pair; used by the fixture and the model-card harness."""
    return [Injection(cell, bucket, direction) for bucket in buckets for cell in cells]
