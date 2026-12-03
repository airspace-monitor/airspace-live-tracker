from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from ml.eta.calibration import (
    ConformalCalibration,
    apply_calibration,
    apply_calibration_scalar,
    fit_conformal_calibration,
    split_calibration_by_flight,
)
from ml.eta.predictor import EtaInput, load_model
from ml.eta.train import prepare_frame, train_and_evaluate


def _synthetic_flights(n_flights: int = 80, seed: int = 7) -> pd.DataFrame:
    """Generate heteroscedastic flights across all three distance bands."""
    rng = np.random.default_rng(seed)
    rows: list[dict[str, object]] = []
    start = datetime(2026, 11, 1, 0, 0, tzinfo=UTC)
    for idx in range(n_flights):
        arrival = start + timedelta(hours=6 * idx)
        airport = ("LOWW", "LZIB", "LHBP")[idx % 3]
        for distance in (25.0, 90.0, 220.0):
            speed = 110.0 + distance * 0.45
            # Noise scales with distance, mimicking real approach uncertainty.
            sigma = 35.0 + distance * 0.9
            target = max(60.0, (distance * 1000.0 / speed) + float(rng.normal(0.0, sigma)))
            snapshot = arrival - timedelta(seconds=target)
            rows.append(
                {
                    "flight_id": f"f-{idx:04d}",
                    "airport_icao": airport,
                    "snapshot_time": snapshot,
                    "arrived_at": arrival,
                    "target_seconds": target,
                    "distance_km": distance,
                    "ground_speed_ms": speed,
                    "baro_altitude_m": 600.0 + distance * 25.0,
                    "height_above_airport_m": 400.0 + distance * 25.0,
                    "vertical_rate_ms": -4.0,
                    "track_diff_deg": float(rng.uniform(-15.0, 15.0)),
                    "hour_of_day": snapshot.hour,
                    "day_of_week": snapshot.isoweekday(),
                    "wind_dir_deg": 270.0,
                    "wind_speed_ms": 6.0,
                    "visibility_m": 10000.0,
                    "ceiling_m": 3000.0,
                    "flight_category": "VFR",
                    "typecode": "A320" if idx % 2 == 0 else "B738",
                }
            )
    return prepare_frame(pd.DataFrame(rows))


def test_split_calibration_is_chronological_and_flight_disjoint() -> None:
    df = _synthetic_flights(n_flights=50)
    proper, cal = split_calibration_by_flight(
        df,
        calibration_fraction=0.2,
        min_calibration_flights=10,
        min_calibration_rows=20,
        min_proper_rows=20,
    )

    assert cal is not None
    assert set(proper["flight_id"]).isdisjoint(set(cal["flight_id"]))
    assert proper["arrived_at"].max() <= cal["arrived_at"].min()
    assert cal["flight_id"].nunique() == 10


def test_cqr_corrects_undercoverage_per_band() -> None:
    rng = np.random.default_rng(123)
    bands = ["0-50"] * 200 + ["150-400"] * 200
    sigmas = np.array([30.0] * 200 + [200.0] * 200)

    # Deliberately too-narrow raw intervals (±0.5 sigma -> ~38% raw coverage).
    y_cal = 1000.0 + rng.normal(0.0, sigmas)
    p10_cal = 1000.0 - 0.5 * sigmas
    p90_cal = 1000.0 + 0.5 * sigmas

    cal = fit_conformal_calibration(
        actual=y_cal,
        p10=p10_cal,
        p90=p90_cal,
        bands=bands,
        calibration_flights=40,
        min_band_rows=100,
    )
    assert cal.method == "cqr_by_band"
    assert cal.band_q_hat_s["150-400"] > cal.band_q_hat_s["0-50"] > 0

    # Evaluate on fresh test draws from the same distribution.
    y_test = 1000.0 + rng.normal(0.0, sigmas)
    p50_test = np.full(len(y_test), 1000.0)
    lo, mid, hi = apply_calibration(
        p10=1000.0 - 0.5 * sigmas,
        p50=p50_test,
        p90=1000.0 + 0.5 * sigmas,
        bands=bands,
        calibration=cal,
    )
    np.testing.assert_array_equal(mid, p50_test)
    assert np.all((lo >= 0) & (lo <= mid) & (mid <= hi))

    coverage = float(np.mean((lo <= y_test) & (y_test <= hi)))
    assert 0.75 <= coverage <= 0.85


def test_apply_calibration_scalar_matches_vectorized_and_preserves_p50() -> None:
    cal = ConformalCalibration(
        method="cqr_by_band",
        target_coverage=0.8,
        alpha=0.2,
        global_q_hat_s=45.0,
        band_q_hat_s={"0-50": 20.0, "150-400": 90.0},
        calibration_rows=300,
        calibration_flights=50,
        band_counts={"0-50": 150, "150-400": 150},
    )
    lo, mid, hi = apply_calibration_scalar(
        p10=10.0, p50=50.0, p90=40.0, band="0-50", calibration=cal
    )
    assert lo == 0.0
    assert mid == 50.0
    assert hi == 60.0

    v_lo, v_mid, v_hi = apply_calibration(
        p10=np.array([10.0]),
        p50=np.array([50.0]),
        p90=np.array([40.0]),
        bands=["0-50"],
        calibration=cal,
    )
    assert (lo, mid, hi) == (float(v_lo[0]), float(v_mid[0]), float(v_hi[0]))


def test_train_and_serve_cqr_end_to_end_and_backward_compat(tmp_path: Path) -> None:
    df = _synthetic_flights(n_flights=120, seed=99)
    holdout_start = df["arrived_at"].quantile(0.75).to_pydatetime()

    metrics = train_and_evaluate(
        df,
        holdout_start=holdout_start,
        output_dir=tmp_path,
        min_train_rows=50,
        min_test_rows=20,
    )

    assert (tmp_path / "calibration.json").exists()
    assert metrics["calibration"]["method"] in {"cqr_by_band", "cqr_global"}  # type: ignore[index]
    assert "raw_coverage_p10_p90" in metrics
    assert "mean_interval_width_min" in metrics
    assert 0.70 <= float(metrics["coverage_p10_p90"]) <= 0.92

    model = load_model(tmp_path)
    assert model is not None
    assert model.calibration is not None

    test_df = df[df["arrived_at"] >= pd.Timestamp(holdout_start)].reset_index(drop=True)
    batch_p10, batch_p50, batch_p90 = model.predict_frame(test_df)

    # Single-row live serving must match batch predict_frame identically.
    first = test_df.iloc[0]
    single = model.predict(
        EtaInput(
            flight_id=str(first["flight_id"]),
            icao24="abc123",
            airport_icao=str(first["airport_icao"]),
            snapshot_time=first["snapshot_time"].to_pydatetime(),
            distance_km=float(first["distance_km"]),
            ground_speed_ms=float(first["ground_speed_ms"]),
            baro_altitude_m=float(first["baro_altitude_m"]),
            height_above_airport_m=float(first["height_above_airport_m"]),
            vertical_rate_ms=float(first["vertical_rate_ms"]),
            track_diff_deg=float(first["track_diff_deg"]),
            hour_of_day=int(first["hour_of_day"]),
            day_of_week=int(first["day_of_week"]),
            wind_dir_deg=float(first["wind_dir_deg"]),
            wind_speed_ms=float(first["wind_speed_ms"]),
            visibility_m=float(first["visibility_m"]),
            ceiling_m=float(first["ceiling_m"]),
            flight_category=str(first["flight_category"]),
            typecode=str(first["typecode"]),
            distance_band=str(first["distance_band"]),
        )
    )
    t0 = first["snapshot_time"].to_pydatetime()
    assert (single.eta_p10 - t0).total_seconds() == pytest.approx(batch_p10[0], abs=1e-6)
    assert (single.eta_p50 - t0).total_seconds() == pytest.approx(batch_p50[0], abs=1e-6)
    assert (single.eta_p90 - t0).total_seconds() == pytest.approx(batch_p90[0], abs=1e-6)

    # Removing calibration.json still loads legacy uncalibrated model artifacts cleanly.
    (tmp_path / "calibration.json").unlink()
    legacy = load_model(tmp_path)
    assert legacy is not None
    assert legacy.calibration is None
    pred_legacy = legacy.predict(
        EtaInput(
            flight_id=str(first["flight_id"]),
            icao24="abc123",
            airport_icao=str(first["airport_icao"]),
            snapshot_time=t0,
            distance_km=float(first["distance_km"]),
            ground_speed_ms=float(first["ground_speed_ms"]),
            baro_altitude_m=float(first["baro_altitude_m"]),
            height_above_airport_m=float(first["height_above_airport_m"]),
            vertical_rate_ms=float(first["vertical_rate_ms"]),
            track_diff_deg=float(first["track_diff_deg"]),
            hour_of_day=int(first["hour_of_day"]),
            day_of_week=int(first["day_of_week"]),
            wind_dir_deg=float(first["wind_dir_deg"]),
            wind_speed_ms=float(first["wind_speed_ms"]),
            visibility_m=float(first["visibility_m"]),
            ceiling_m=float(first["ceiling_m"]),
            flight_category=str(first["flight_category"]),
            typecode=str(first["typecode"]),
            distance_band=str(first["distance_band"]),
        )
    )
    assert pred_legacy.eta_p10 <= pred_legacy.eta_p50 <= pred_legacy.eta_p90
