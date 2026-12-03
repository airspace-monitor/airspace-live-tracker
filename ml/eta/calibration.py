"""Split Conformalized Quantile Regression (CQR) for ETA p10–p90 intervals.

LightGBM quantile models routinely undercover out-of-sample (e.g. 0.757 vs target 0.80 ± 0.05 in
docs/06-ml.md#2--arrival-time-eta). Split CQR (Romano, Patterson & Candès, 2019) calibrates the
upper and lower quantile boosters on a chronological, whole-flight calibration slice held out from
the end of the training window:

1. Compute nonconformity scores `s_i = max(p10_i - y_i, y_i - p90_i)` on calibration rows.
2. Take the finite-sample `(1 - alpha)` quantile `q_hat` (globally and per reporting distance band
   `0-50`, `50-150`, `150-400` km when enough calibration rows exist).
3. Adjust intervals to `[max(0, min(p50, p10 - q_hat)), max(p50, p90 + q_hat)]`.

Because `p50` can be trained on 100% of the training window and is never shifted by `q_hat`, point
MAE is preserved while interval coverage is calibrated to the target 80% level across bands.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd

TARGET_COVERAGE = 0.80
DEFAULT_ALPHA = 1.0 - TARGET_COVERAGE
COVERAGE_TOLERANCE = 0.05


@dataclass(frozen=True, slots=True)
class ConformalCalibration:
    """Serialized as `calibration.json` inside an ETA model directory."""

    method: str
    target_coverage: float
    alpha: float
    global_q_hat_s: float
    band_q_hat_s: dict[str, float]
    calibration_rows: int
    calibration_flights: int
    band_counts: dict[str, int]

    @classmethod
    def uncalibrated(cls, *, alpha: float = DEFAULT_ALPHA) -> ConformalCalibration:
        return cls(
            method="uncalibrated",
            target_coverage=round(1.0 - alpha, 4),
            alpha=round(alpha, 4),
            global_q_hat_s=0.0,
            band_q_hat_s={},
            calibration_rows=0,
            calibration_flights=0,
            band_counts={},
        )

    def q_hat_for_band(self, band: str) -> float:
        return self.band_q_hat_s.get(band, self.global_q_hat_s)

    def to_dict(self) -> dict[str, Any]:
        return {
            "method": self.method,
            "target_coverage": self.target_coverage,
            "alpha": self.alpha,
            "global_q_hat_s": self.global_q_hat_s,
            "band_q_hat_s": dict(sorted(self.band_q_hat_s.items())),
            "calibration_rows": self.calibration_rows,
            "calibration_flights": self.calibration_flights,
            "band_counts": dict(sorted(self.band_counts.items())),
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> ConformalCalibration:
        alpha = float(raw.get("alpha", DEFAULT_ALPHA))
        return cls(
            method=str(raw.get("method", "cqr_by_band")),
            target_coverage=float(raw.get("target_coverage", 1.0 - alpha)),
            alpha=alpha,
            global_q_hat_s=float(raw.get("global_q_hat_s", 0.0)),
            band_q_hat_s={str(k): float(v) for k, v in dict(raw.get("band_q_hat_s", {})).items()},
            calibration_rows=int(raw.get("calibration_rows", 0)),
            calibration_flights=int(raw.get("calibration_flights", 0)),
            band_counts={str(k): int(v) for k, v in dict(raw.get("band_counts", {})).items()},
        )


def finite_sample_quantile(scores: np.ndarray, *, alpha: float = DEFAULT_ALPHA) -> float:
    """The `ceil((n + 1) * (1 - alpha)) / n` order statistic required by split conformal."""
    n = len(scores)
    if n == 0:
        raise ValueError("cannot compute conformal quantile on empty scores")
    ordered = np.sort(np.asarray(scores, dtype=float))
    rank = min(n, max(1, math.ceil((n + 1) * (1.0 - alpha))))
    return float(ordered[rank - 1])


def split_calibration_by_flight(
    train: pd.DataFrame,
    *,
    calibration_fraction: float = 0.20,
    min_calibration_flights: int = 10,
    min_calibration_rows: int = 50,
    min_proper_rows: int = 50,
) -> tuple[pd.DataFrame, pd.DataFrame | None]:
    """Split `train` chronologically by whole flight into `(proper_train, calibration)`.

    Returns `(train, None)` when the training frame is too small for a reliable split (for
    example in tiny unit-test fixtures).
    """
    if not 0.0 < calibration_fraction < 0.5:
        raise ValueError("calibration_fraction must be in (0, 0.5)")

    flight_arrivals = train.groupby("flight_id", sort=False)["arrived_at"].max().sort_values()
    n_flights = len(flight_arrivals)
    if n_flights < min_calibration_flights + 2:
        return train, None

    n_cal_flights = max(min_calibration_flights, int(round(n_flights * calibration_fraction)))
    if n_cal_flights >= n_flights - 1:
        return train, None

    cal_ids = set(flight_arrivals.iloc[-n_cal_flights:].index)
    cal_mask = train["flight_id"].isin(cal_ids)
    proper_train = train[~cal_mask].copy()
    calibration = train[cal_mask].copy()

    if len(calibration) < min_calibration_rows or len(proper_train) < min_proper_rows:
        return train, None
    return proper_train, calibration


def fit_conformal_calibration(
    *,
    actual: np.ndarray,
    p10: np.ndarray,
    p90: np.ndarray,
    bands: Sequence[str],
    calibration_flights: int,
    alpha: float = DEFAULT_ALPHA,
    min_band_rows: int = 100,
) -> ConformalCalibration:
    """Fit global and per-distance-band CQR shifts from calibration predictions."""
    y = np.asarray(actual, dtype=float)
    lo = np.asarray(p10, dtype=float)
    hi = np.asarray(p90, dtype=float)
    if not (len(y) == len(lo) == len(hi) == len(bands)):
        raise ValueError("calibration arrays and bands must have the same length")
    if len(y) == 0:
        return ConformalCalibration.uncalibrated(alpha=alpha)

    scores = np.maximum(lo - y, y - hi)
    global_q = finite_sample_quantile(scores, alpha=alpha)

    band_array = np.asarray(list(bands), dtype=object)
    band_q: dict[str, float] = {}
    band_counts: dict[str, int] = {}
    for band in sorted(set(band_array)):
        mask = band_array == band
        count = int(mask.sum())
        band_counts[str(band)] = count
        if count >= min_band_rows:
            band_q[str(band)] = finite_sample_quantile(scores[mask], alpha=alpha)

    return ConformalCalibration(
        method="cqr_by_band" if band_q else "cqr_global",
        target_coverage=round(1.0 - alpha, 4),
        alpha=round(alpha, 4),
        global_q_hat_s=global_q,
        band_q_hat_s=band_q,
        calibration_rows=len(y),
        calibration_flights=calibration_flights,
        band_counts=band_counts,
    )


def apply_calibration(
    *,
    p10: np.ndarray,
    p50: np.ndarray,
    p90: np.ndarray,
    bands: Sequence[str],
    calibration: ConformalCalibration | None,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Apply CQR shifts and enforce `0 <= p10 <= p50 <= p90` without distorting `p50`."""
    lo = np.asarray(p10, dtype=float)
    mid = np.maximum(0.0, np.asarray(p50, dtype=float))
    hi = np.asarray(p90, dtype=float)
    if calibration is None or calibration.method == "uncalibrated":
        p10_out = np.maximum(0.0, np.minimum(lo, mid))
        p90_out = np.maximum(hi, mid)
        return p10_out, mid, p90_out

    shifts = np.asarray([calibration.q_hat_for_band(str(b)) for b in bands], dtype=float)
    p10_out = np.maximum(0.0, np.minimum(mid, lo - shifts))
    p90_out = np.maximum(mid, hi + shifts)
    return p10_out, mid, p90_out


def apply_calibration_scalar(
    *,
    p10: float,
    p50: float,
    p90: float,
    band: str,
    calibration: ConformalCalibration | None,
) -> tuple[float, float, float]:
    """Scalar equivalent of `apply_calibration` for single-row live serving."""
    mid = max(0.0, p50)
    if calibration is None or calibration.method == "uncalibrated":
        return max(0.0, min(p10, mid)), mid, max(p90, mid)
    shift = calibration.q_hat_for_band(band)
    return max(0.0, min(mid, p10 - shift)), mid, max(mid, p90 + shift)


def is_coverage_in_target(
    coverage: float,
    *,
    target: float = TARGET_COVERAGE,
    tolerance: float = COVERAGE_TOLERANCE,
) -> bool:
    return (target - tolerance) <= coverage <= (target + tolerance)
