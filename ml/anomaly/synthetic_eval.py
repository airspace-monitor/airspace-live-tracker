"""Legacy synthetic calibration helper for anomaly v1.

Superseded for production validation by `ml.anomaly.holdout_eval`, which injects ±30–80%
1–3 hour perturbations into a real 7-day hold-out week of `agg.traffic_h3_15m` against a
leak-free 28-day baseline. This helper simulates noise within ±1 MAD around baseline medians
(so non-injected false positives cannot occur) and is kept only for backwards compatibility
with early unit tests.
"""

from __future__ import annotations

import random
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from ml.anomaly.evaluate import Flag, Injection, precision_recall

Z_THRESHOLD = 3.0
MIN_MAGNITUDE = 2.0


@dataclass(frozen=True, slots=True)
class BaselineSample:
    h3_r4: int
    median: float
    mad: float


def _z(observed: float, median: float, mad: float) -> float:
    return (observed - median) / (1.4826 * mad + 0.05)


def evaluate_synthetic(
    rows: Sequence[BaselineSample],
    *,
    seed: int = 20261201,
    injection_rate: float = 0.1,
    horizon: int = 4,
) -> dict[str, float]:
    """Return precision/recall of persistent flags and a synthetic flags/day rate."""
    if not rows:
        raise ValueError("at least one baseline sample is required")
    if not 0 <= injection_rate <= 1:
        raise ValueError("injection_rate must be in [0, 1]")
    if horizon < 2:
        raise ValueError("horizon must be at least 2")

    rng = random.Random(seed)
    base = datetime(2026, 1, 1, tzinfo=UTC)
    flagged: set[tuple[int, int, str]] = set()
    truth_high: set[tuple[int, int]] = set()

    for row in rows:
        injected = [False] * horizon
        delta = 0.0
        if rng.random() < injection_rate:
            start = rng.randrange(horizon - 1)
            injected[start] = injected[start + 1] = True
            delta = max(row.median * 0.6, row.mad * 4.0, MIN_MAGNITUDE)
            truth_high.update({(row.h3_r4, start), (row.h3_r4, start + 1)})
        for day in range(horizon):
            normal = max(0.0, row.median + rng.uniform(-1.0, 1.0) * row.mad)
            value = normal + (delta if injected[day] else 0.0)
            z = _z(value, row.median, row.mad)
            if abs(z) >= Z_THRESHOLD and max(value, row.median) >= MIN_MAGNITUDE:
                flagged.add((row.h3_r4, day, "high" if z > 0 else "low"))

    persistent_predicted = {
        (cell, day, direction)
        for cell, day, direction in flagged
        if (cell, day - 1, direction) in flagged
    }
    persistent_truth = {
        (cell, day, "high") for cell, day in truth_high if (cell, day - 1) in truth_high
    }
    precision, recall = precision_recall(
        [
            Flag(cell, base + timedelta(days=day), direction)
            for cell, day, direction in persistent_predicted
        ],
        [
            Injection(cell, base + timedelta(days=day), direction)
            for cell, day, direction in persistent_truth
        ],
    )
    return {
        "n_baselines": float(len(rows)),
        "n_persistent_flags": float(len(persistent_predicted)),
        "n_injected_persistent": float(len(persistent_truth)),
        "precision": precision,
        "recall": recall,
        "persistent_flags_per_day": len(persistent_predicted) / horizon,
    }
