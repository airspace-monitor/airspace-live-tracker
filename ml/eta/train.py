"""Train the M4.7 ETA quantile models.

The CLI reads a feature CSV produced by `ml/eta/dataset_features.sql`, assigns whole flights to a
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

from ml.eta.baselines import EtaRow, b1_table, last_full_week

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
    frame: pd.DataFrame, holdout_start: datetime
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Keep every snapshot of a flight on one side of the hold-out."""
    cutoff = pd.Timestamp(holdout_start)
    if cutoff.tzinfo is None:
        cutoff = cutoff.tz_localize("UTC")
    train = frame[frame["arrived_at"] < cutoff].copy()
    test = frame[frame["arrived_at"] >= cutoff].copy()
    if train.empty or test.empty:
        raise ValueError(
            "time split produced an empty train or test set; choose a different --holdout-start"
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


def _prepare_categories(
    train: pd.DataFrame, test: pd.DataFrame
) -> tuple[pd.DataFrame, pd.DataFrame]:
    train_features = _feature_frame(train)
    test_features = _feature_frame(test)
    for column in CATEGORICAL_FEATURES:
        if column not in train_features:
            continue
        categories = sorted(
            set(train_features[column].astype(str)) | set(test_features[column].astype(str))
        )
        train_features[column] = pd.Categorical(
            train_features[column].astype(str), categories=categories
        )
        test_features[column] = pd.Categorical(
            test_features[column].astype(str), categories=categories
        )
    return train_features, test_features


def evaluate_predictions(
    *,
    train: pd.DataFrame,
    test: pd.DataFrame,
    p10: np.ndarray,
    p50: np.ndarray,
    p90: np.ndarray,
) -> dict[str, object]:
    """Evaluate quantile predictions against B0/B1 on the same test rows."""
    actual = test[TARGET].to_numpy(dtype=float)
    n = len(actual)
    if n == 0:
        raise ValueError("test set is empty")

    b0_errors: list[float] = []
    b1_errors: list[float] = []
    model_by_band: dict[str, list[float]] = defaultdict(list)
    b1_by_band: dict[str, list[float]] = defaultdict(list)
    table = b1_table(_eta_rows(train))
    test_rows = _eta_rows(test)
    for row, actual_value, predicted in zip(test_rows, actual, p50, strict=True):
        absolute = abs(predicted - actual_value)
        model_by_band[row.band].append(absolute)
        if row.b0 is not None:
            b0_errors.append(abs(row.b0 - actual_value))
        b1 = table.get((row.airport_icao, row.band))
        if b1 is not None:
            error = abs(b1 - actual_value)
            b1_errors.append(error)
            b1_by_band[row.band].append(error)

    model_abs = np.abs(p50 - actual)
    coverage = np.mean((p10 <= actual) & (actual <= p90))
    bands: dict[str, dict[str, object]] = {}
    for band, errors in model_by_band.items():
        bands[band] = {
            "n": len(errors),
            "model_mae_min": float(np.mean(errors) / 60),
            "b1_mae_min": float(np.mean(b1_by_band[band]) / 60) if b1_by_band.get(band) else None,
        }

    return {
        "n_test": n,
        "n_flights_train": int(train["flight_id"].nunique()),
        "n_flights_test": int(test["flight_id"].nunique()),
        "model_mae_min": float(model_abs.mean() / 60),
        "coverage_p10_p90": float(coverage),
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
    output_dir: Path,
    min_train_rows: int = 100,
    min_test_rows: int = 50,
) -> dict[str, object]:
    """Fit p10/p50/p90, evaluate and write artifacts; returns the metrics JSON object."""
    train, test = split_by_flight(frame, holdout_start)
    if len(train) < min_train_rows:
        raise ValueError(f"train set has {len(train)} rows; need at least {min_train_rows}")
    if len(test) < min_test_rows:
        raise ValueError(f"test set has {len(test)} rows; need at least {min_test_rows}")

    import lightgbm as lgb

    x_train, x_test = _prepare_categories(train, test)
    categorical = [column for column in CATEGORICAL_FEATURES if column in x_train]
    y_train = train[TARGET].to_numpy(dtype=float)

    predictions: dict[float, np.ndarray] = {}
    models: dict[float, object] = {}
    params = {
        "objective": "quantile",
        "n_estimators": 500,
        "learning_rate": 0.05,
        "num_leaves": 31,
        "min_child_samples": 20,
        "subsample": 0.8,
        "colsample_bytree": 0.8,
        "random_state": 42,
        "verbosity": -1,
    }
    for quantile in (0.1, 0.5, 0.9):
        model = lgb.LGBMRegressor(alpha=quantile, **params)
        model.fit(x_train, y_train, categorical_feature=categorical)
        predictions[quantile] = model.predict(x_test)
        models[quantile] = model

    p10 = predictions[0.1]
    p50 = np.maximum(predictions[0.5], p10)
    p90 = np.maximum(predictions[0.9], p50)
    metrics = evaluate_predictions(train=train, test=test, p10=p10, p50=p50, p90=p90)
    metrics["beats_b1"] = should_promote(
        challenger_mae=float(metrics["model_mae_min"]),
        champion_mae=None,
        b1_mae=metrics["b1_mae_min"] if isinstance(metrics["b1_mae_min"], float) else None,
    )
    metrics.update(
        {
            "train_rows": len(train),
            "test_rows": len(test),
            "data_start": str(frame["snapshot_time"].min()),
            "data_end": str(frame["arrived_at"].max()),
            "holdout_start": holdout_start.isoformat(),
            "features": [column for column in FEATURES if column in x_train],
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
    return metrics


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv", type=Path)
    parser.add_argument("--holdout-start", help="ISO timestamp; default: last full UTC week")
    parser.add_argument("--output-dir", type=Path, default=Path("ml/eta/artifacts"))
    parser.add_argument("--min-train-rows", type=int, default=100)
    parser.add_argument("--min-test-rows", type=int, default=50)
    args = parser.parse_args()

    holdout = (
        datetime.fromisoformat(args.holdout_start.replace("Z", "+00:00")).astimezone(UTC)
        if args.holdout_start
        else last_full_week(datetime.now(UTC))[0]
    )
    metrics = train_and_evaluate(
        prepare_frame(pd.read_csv(args.csv)),
        holdout_start=holdout,
        output_dir=args.output_dir,
        min_train_rows=args.min_train_rows,
        min_test_rows=args.min_test_rows,
    )
    print(json.dumps(metrics, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
