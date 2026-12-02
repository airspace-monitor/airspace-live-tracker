"""Train the M4.7 ETA quantile models.

The CLI reads a feature CSV produced by `ml/eta/extract_range.sh`, assigns whole flights to a
time-based hold-out, trains LightGBM p10/p50/p90 quantile regressors, evaluates them against B0/B1
and writes the model artifacts and metrics. MLflow/Dagster promotion is deliberately a thin wrapper
around this script.
"""

import argparse
import json
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd

from ml.eta.baselines import B1Baseline, EtaRow, b1_baseline, last_full_week
from ml.eta.calibration import (
    ConformalCalibration,
    apply_calibration,
    fit_conformal_calibration,
    is_coverage_in_target,
    split_calibration_by_flight,
)

NUMERIC_FEATURES = [
    "distance_km",
    "ground_speed_ms",
    "baro_altitude_m",
    "height_above_airport_m",
    "vertical_rate_ms",
    "track_diff_deg",
    "hour_of_day",
    "day_of_week",
    "wind_dir_deg",
    "wind_speed_ms",
    "visibility_m",
    "ceiling_m",
]
CATEGORICAL_FEATURES = ["airport_icao", "flight_category", "typecode", "distance_band"]
FEATURES = NUMERIC_FEATURES + CATEGORICAL_FEATURES
TARGET = "target_seconds"


def _band(distance: float) -> str:
    if distance < 50:
        return "0-50"
    if distance < 150:
        return "50-150"
    return "150-400"


def prepare_frame(raw: pd.DataFrame) -> pd.DataFrame:
    """Validate and normalize the feature CSV; the SQL is the source of the values."""
    required = {"flight_id", "airport_icao", "snapshot_time", "arrived_at", TARGET, "distance_km"}
    missing = required - set(raw.columns)
    if missing:
        raise ValueError(f"feature CSV is missing columns: {sorted(missing)}")

    frame = raw.copy()
    frame["snapshot_time"] = pd.to_datetime(frame["snapshot_time"], utc=True)
    frame["arrived_at"] = pd.to_datetime(frame["arrived_at"], utc=True)
    for column in NUMERIC_FEATURES:
        if column in frame:
            frame[column] = pd.to_numeric(frame[column], errors="coerce")
    for column in CATEGORICAL_FEATURES:
        if column in frame:
            frame[column] = frame[column].fillna("unknown").astype(str)
    if "distance_band" not in frame:
        frame["distance_band"] = frame["distance_km"].map(_band)
    frame[TARGET] = pd.to_numeric(frame[TARGET], errors="coerce")
    frame["distance_km"] = pd.to_numeric(frame["distance_km"], errors="coerce")

    frame = frame[
        frame[TARGET].notna()
        & (frame[TARGET] > 0)
        & frame["distance_km"].notna()
        & frame["snapshot_time"].notna()
        & frame["arrived_at"].notna()
    ].copy()
    if frame.empty:
        raise ValueError("no usable labelled rows after filtering")
    return frame


def split_by_flight(
    frame: pd.DataFrame,
    holdout_start: datetime,
    holdout_end: datetime | None = None,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Keep every snapshot of a flight on one side of the hold-out.

    Train flights arrive before ``holdout_start``; test flights arrive in
    ``[holdout_start, holdout_end)``. Flights arriving after ``holdout_end`` are excluded so the
    final split is the documented full week, not the current partial week.
    """
    cutoff = pd.Timestamp(holdout_start)
    if cutoff.tzinfo is None:
        cutoff = cutoff.tz_localize("UTC")
    end = pd.Timestamp(holdout_end) if holdout_end is not None else None
    if end is not None and end.tzinfo is None:
        end = end.tz_localize("UTC")
    train = frame[frame["arrived_at"] < cutoff].copy()
    test_mask = frame["arrived_at"] >= cutoff
    if end is not None:
        test_mask &= frame["arrived_at"] < end
    test = frame[test_mask].copy()
    if train.empty or test.empty:
        raise ValueError(
            "time split produced an empty train or test set; choose a different "
            "--holdout-start/--holdout-end"
        )
    if set(train["flight_id"]) & set(test["flight_id"]):
        raise ValueError("a flight appears in both train and test")
    return train, test


def _eta_rows(frame: pd.DataFrame) -> list[EtaRow]:
    rows: list[EtaRow] = []
    for row in frame.itertuples(index=False):
        speed = getattr(row, "ground_speed_ms", None)
        rows.append(
            EtaRow(
                flight_id=str(row.flight_id),
                airport_icao=str(row.airport_icao),
                snapshot_time=row.snapshot_time.to_pydatetime(),
                arrived_at=row.arrived_at.to_pydatetime(),
                distance_km=float(row.distance_km),
                ground_speed_ms=None if pd.isna(speed) else float(speed),
            )
        )
    return rows


def _feature_frame(frame: pd.DataFrame) -> pd.DataFrame:
    columns = [column for column in FEATURES if column in frame]
    return frame[columns].copy()


def _encode_features(frame: pd.DataFrame, categories: dict[str, list[str]]) -> pd.DataFrame:
    """Encode feature columns using fixed training categories (unseen values -> 'unknown')."""
    encoded = _feature_frame(frame)
    for column, cats in categories.items():
        if column not in encoded:
            continue
        values = encoded[column].astype(str)
        encoded[column] = pd.Categorical(
            values.where(values.isin(cats), "unknown"),
            categories=cats,
        )
    return encoded


def _prepare_categories(
    train: pd.DataFrame, test: pd.DataFrame
) -> tuple[pd.DataFrame, pd.DataFrame]:
    categories = _categories(train)
    return _encode_features(train, categories), _encode_features(test, categories)


def _categories(train: pd.DataFrame) -> dict[str, list[str]]:
    """The exact category order saved with the model and used by serving."""
    return {
        column: sorted(set(train[column].astype(str)) | {"unknown"})
        for column in CATEGORICAL_FEATURES
        if column in train
    }


def evaluate_predictions(
    *,
    train: pd.DataFrame,
    test: pd.DataFrame,
    p10: np.ndarray,
    p50: np.ndarray,
    p90: np.ndarray,
    raw_p10: np.ndarray | None = None,
    raw_p90: np.ndarray | None = None,
) -> dict[str, object]:
    """Evaluate quantile predictions against B0/B1 on the same test rows."""
    actual = test[TARGET].to_numpy(dtype=float)
    n = len(actual)
    if n == 0:
        raise ValueError("test set is empty")

    raw_lo = p10 if raw_p10 is None else np.asarray(raw_p10, dtype=float)
    raw_hi = p90 if raw_p90 is None else np.asarray(raw_p90, dtype=float)

    b0_errors: list[float] = []
    b1_errors: list[float] = []
    model_on_b1_errors: list[float] = []
    model_by_band: dict[str, list[float]] = defaultdict(list)
    b1_by_band: dict[str, list[float]] = defaultdict(list)
    covered_by_band: dict[str, list[bool]] = defaultdict(list)
    raw_covered_by_band: dict[str, list[bool]] = defaultdict(list)
    width_by_band: dict[str, list[float]] = defaultdict(list)
    baseline: B1Baseline = b1_baseline(_eta_rows(train))
    test_rows = _eta_rows(test)
    for row, actual_value, lo, predicted, hi, r_lo, r_hi in zip(
        test_rows, actual, p10, p50, p90, raw_lo, raw_hi, strict=True
    ):
        absolute = abs(predicted - actual_value)
        model_by_band[row.band].append(absolute)
        covered_by_band[row.band].append(bool(lo <= actual_value <= hi))
        raw_covered_by_band[row.band].append(bool(r_lo <= actual_value <= r_hi))
        width_by_band[row.band].append(float(hi - lo))
        if row.b0 is not None:
            b0_errors.append(abs(row.b0 - actual_value))
        b1 = baseline.predict(row)
        if b1 is not None:
            error = abs(b1 - actual_value)
            b1_errors.append(error)
            model_on_b1_errors.append(absolute)
            b1_by_band[row.band].append(error)

    model_abs = np.abs(p50 - actual)
    coverage = float(np.mean((p10 <= actual) & (actual <= p90)))
    raw_coverage = float(np.mean((raw_lo <= actual) & (actual <= raw_hi)))
    mean_width_min = float(np.mean(p90 - p10) / 60)
    raw_mean_width_min = float(np.mean(raw_hi - raw_lo) / 60)
    bands: dict[str, dict[str, object]] = {}
    for band, errors in model_by_band.items():
        bands[band] = {
            "n": len(errors),
            "model_mae_min": float(np.mean(errors) / 60),
            "b1_mae_min": float(np.mean(b1_by_band[band]) / 60) if b1_by_band.get(band) else None,
            "coverage_p10_p90": float(np.mean(covered_by_band[band])),
            "raw_coverage_p10_p90": float(np.mean(raw_covered_by_band[band])),
            "mean_interval_width_min": float(np.mean(width_by_band[band]) / 60),
        }

    return {
        "n_test": n,
        "n_flights_train": int(train["flight_id"].nunique()),
        "n_flights_test": int(test["flight_id"].nunique()),
        "model_mae_min": float(model_abs.mean() / 60),
        "model_mae_min_b1_rows": float(np.mean(model_on_b1_errors) / 60)
        if model_on_b1_errors
        else None,
        "coverage_p10_p90": coverage,
        "raw_coverage_p10_p90": raw_coverage,
        "mean_interval_width_min": mean_width_min,
        "raw_mean_interval_width_min": raw_mean_width_min,
        "b0_n": len(b0_errors),
        "b0_mae_min": None if not b0_errors else float(np.mean(b0_errors) / 60),
        "b1_n": len(b1_errors),
        "b1_mae_min": None if not b1_errors else float(np.mean(b1_errors) / 60),
        "bands": bands,
    }


def should_promote(
    *, challenger_mae: float, champion_mae: float | None, b1_mae: float | None
) -> bool:
    """The M4.7 rule: beat both the current champion and B1 on the same hold-out."""
    if b1_mae is None or challenger_mae >= b1_mae:
        return False
    return champion_mae is None or challenger_mae < champion_mae


def train_and_evaluate(
    frame: pd.DataFrame,
    *,
    holdout_start: datetime,
    holdout_end: datetime | None = None,
    output_dir: Path,
    min_train_rows: int = 100,
    min_test_rows: int = 50,
) -> dict[str, object]:
    """Fit p10/p50/p90, evaluate and write artifacts; returns the metrics JSON object."""
    train, test = split_by_flight(frame, holdout_start, holdout_end)
    if len(train) < min_train_rows:
        raise ValueError(f"train set has {len(train)} rows; need at least {min_train_rows}")
    if len(test) < min_test_rows:
        raise ValueError(f"test set has {len(test)} rows; need at least {min_test_rows}")
    if holdout_end is not None:
        end = pd.Timestamp(holdout_end)
        if end.tzinfo is None:
            end = end.tz_localize("UTC")
        rows_after_holdout = int((frame["arrived_at"] >= end).sum())
    else:
        rows_after_holdout = 0

    import lightgbm as lgb

    categories = _categories(train)
    x_train = _encode_features(train, categories)
    x_test = _encode_features(test, categories)
    categorical = [column for column in CATEGORICAL_FEATURES if column in x_train]
    y_train = train[TARGET].to_numpy(dtype=float)

    params = {
        "objective": "quantile",
        "n_estimators": 500,
        "learning_rate": 0.05,
        "num_leaves": 31,
        "min_child_samples": 20,
        "subsample": 0.8,
        "subsample_freq": 1,
        "colsample_bytree": 0.8,
        "random_state": 42,
        "verbosity": -1,
    }

    # Train p50 on 100% of the training window so point MAE loses no data.
    model_p50 = lgb.LGBMRegressor(alpha=0.5, **params)
    model_p50.fit(x_train, y_train, categorical_feature=categorical)
    raw_p50 = np.asarray(model_p50.predict(x_test), dtype=float)

    # Split CQR: fit p10/p90 on the chronological proper-train prefix and calibrate conformal
    # shifts on the most recent pre-holdout flights (zero flight leakage, shared categories).
    proper_train, cal_frame = split_calibration_by_flight(train)
    if cal_frame is not None:
        x_proper = _encode_features(proper_train, categories)
        y_proper = proper_train[TARGET].to_numpy(dtype=float)
        x_cal = _encode_features(cal_frame, categories)
        y_cal = cal_frame[TARGET].to_numpy(dtype=float)
    else:
        x_proper = x_train
        y_proper = y_train
        x_cal = None
        y_cal = None

    model_p10 = lgb.LGBMRegressor(alpha=0.1, **params)
    model_p10.fit(x_proper, y_proper, categorical_feature=categorical)
    model_p90 = lgb.LGBMRegressor(alpha=0.9, **params)
    model_p90.fit(x_proper, y_proper, categorical_feature=categorical)

    if cal_frame is not None and x_cal is not None and y_cal is not None:
        calibration = fit_conformal_calibration(
            actual=y_cal,
            p10=np.asarray(model_p10.predict(x_cal), dtype=float),
            p90=np.asarray(model_p90.predict(x_cal), dtype=float),
            bands=cal_frame["distance_band"].astype(str).tolist(),
            calibration_flights=int(cal_frame["flight_id"].nunique()),
        )
    else:
        calibration = ConformalCalibration.uncalibrated()

    models: dict[float, object] = {0.1: model_p10, 0.5: model_p50, 0.9: model_p90}
    raw_p10 = np.asarray(model_p10.predict(x_test), dtype=float)
    raw_p90 = np.asarray(model_p90.predict(x_test), dtype=float)
    test_bands = test["distance_band"].astype(str).tolist()
    raw_lo, p50, raw_hi = apply_calibration(
        p10=raw_p10, p50=raw_p50, p90=raw_p90, bands=test_bands, calibration=None
    )
    p10, p50, p90 = apply_calibration(
        p10=raw_p10, p50=raw_p50, p90=raw_p90, bands=test_bands, calibration=calibration
    )

    metrics = evaluate_predictions(
        train=train,
        test=test,
        p10=p10,
        p50=p50,
        p90=p90,
        raw_p10=raw_lo,
        raw_p90=raw_hi,
    )
    metrics["beats_b1"] = should_promote(
        challenger_mae=float(metrics["model_mae_min_b1_rows"])
        if isinstance(metrics["model_mae_min_b1_rows"], float)
        else float("inf"),
        champion_mae=None,
        b1_mae=metrics["b1_mae_min"] if isinstance(metrics["b1_mae_min"], float) else None,
    )
    metrics.update(
        {
            "train_rows": len(train),
            "test_rows": len(test),
            "rows_after_holdout": rows_after_holdout,
            "data_start": str(frame["snapshot_time"].min()),
            "data_end": str(frame["arrived_at"].max()),
            "holdout_start": holdout_start.isoformat(),
            "holdout_end": None if holdout_end is None else holdout_end.isoformat(),
            "features": [column for column in FEATURES if column in x_train],
            "calibration": calibration.to_dict(),
            "interval_calibrated": bool(
                calibration.method != "uncalibrated"
                and is_coverage_in_target(float(metrics["coverage_p10_p90"]))
            ),
            "model_version": f"eta@local-{datetime.now(UTC):%Y%m%dT%H%M%SZ}",
        }
    )

    output_dir.mkdir(parents=True, exist_ok=True)
    for quantile, model in models.items():
        model.booster_.save_model(str(output_dir / f"eta_p{int(quantile * 100)}.txt"))
    (output_dir / "metrics.json").write_text(
        json.dumps(metrics, indent=2, sort_keys=True), encoding="utf-8"
    )
    (output_dir / "features.json").write_text(
        json.dumps(metrics["features"], indent=2), encoding="utf-8"
    )
    (output_dir / "categories.json").write_text(
        json.dumps(categories, indent=2, sort_keys=True), encoding="utf-8"
    )
    (output_dir / "calibration.json").write_text(
        json.dumps(calibration.to_dict(), indent=2, sort_keys=True), encoding="utf-8"
    )
    return metrics


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv", type=Path)
    parser.add_argument("--holdout-start", help="ISO timestamp; default: last full UTC week")
    parser.add_argument("--holdout-end", help="ISO timestamp; default: last full UTC week end")
    parser.add_argument("--output-dir", type=Path, default=Path("ml/eta/artifacts"))
    parser.add_argument("--min-train-rows", type=int, default=100)
    parser.add_argument("--min-test-rows", type=int, default=50)
    args = parser.parse_args()

    if args.holdout_start:
        holdout_start = datetime.fromisoformat(
            args.holdout_start.replace("Z", "+00:00")
        ).astimezone(UTC)
        holdout_end = (
            datetime.fromisoformat(args.holdout_end.replace("Z", "+00:00")).astimezone(UTC)
            if args.holdout_end
            else None
        )
    else:
        holdout_start, holdout_end = last_full_week(datetime.now(UTC))
        if args.holdout_end:
            holdout_end = datetime.fromisoformat(
                args.holdout_end.replace("Z", "+00:00")
            ).astimezone(UTC)
    metrics = train_and_evaluate(
        prepare_frame(pd.read_csv(args.csv)),
        holdout_start=holdout_start,
        holdout_end=holdout_end,
        output_dir=args.output_dir,
        min_train_rows=args.min_train_rows,
        min_test_rows=args.min_test_rows,
    )
    print(json.dumps(metrics, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
