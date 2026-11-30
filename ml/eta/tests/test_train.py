from datetime import UTC, datetime, timedelta

import pandas as pd

from ml.eta.train import evaluate_predictions, prepare_frame, should_promote, split_by_flight


def frame() -> pd.DataFrame:
    rows = []
    for flight, arrival, distance in (
        ("train-flight", datetime(2026, 11, 20, 12, tzinfo=UTC), 20.0),
        ("test-flight", datetime(2026, 11, 28, 12, tzinfo=UTC), 20.0),
    ):
        for minutes in (0, 1, 2):
            snapshot = arrival - timedelta(minutes=minutes)
            rows.append(
                {
                    "flight_id": flight,
                    "airport_icao": "LOWW",
                    "snapshot_time": snapshot,
                    "arrived_at": arrival,
                    "target_seconds": (arrival - snapshot).total_seconds(),
                    "distance_km": distance,
                    "ground_speed_ms": 50.0,
                    "baro_altitude_m": 1000.0,
                    "height_above_airport_m": 800.0,
                    "vertical_rate_ms": -3.0,
                    "track_diff_deg": 2.0,
                    "hour_of_day": 12,
                    "day_of_week": 5,
                    "wind_speed_ms": 5.0,
                    "visibility_m": 10000,
                    "ceiling_m": 3000,
                    "flight_category": "VFR",
                    "typecode": "A320",
                }
            )
    return pd.DataFrame(rows)


def test_prepare_frame_derives_bands_and_keeps_positive_targets() -> None:
    prepared = prepare_frame(frame())

    assert set(prepared["distance_band"]) == {"0-50"}
    assert (prepared["target_seconds"] > 0).all()


def test_split_keeps_a_flight_on_one_side() -> None:
    prepared = prepare_frame(frame())
    train, test = split_by_flight(
        prepared,
        datetime(2026, 11, 27, tzinfo=UTC),
        datetime(2026, 11, 29, tzinfo=UTC),
    )

    assert set(train["flight_id"]) == {"train-flight"}
    assert set(test["flight_id"]) == {"test-flight"}


def test_split_excludes_flights_after_the_holdout_end() -> None:
    prepared = prepare_frame(frame())
    extra = prepared.iloc[[0]].copy()
    extra["flight_id"] = "after-flight"
    extra["arrived_at"] = datetime(2026, 12, 1, tzinfo=UTC)
    prepared = pd.concat([prepared, extra], ignore_index=True)

    _, test = split_by_flight(
        prepared,
        datetime(2026, 11, 27, tzinfo=UTC),
        datetime(2026, 11, 29, tzinfo=UTC),
    )

    assert "after-flight" not in set(test["flight_id"])


def test_evaluate_reports_model_b0_b1_and_coverage() -> None:
    prepared = prepare_frame(frame())
    train, test = split_by_flight(prepared, datetime(2026, 11, 27, tzinfo=UTC))
    actual = test["target_seconds"].to_numpy(dtype=float)

    result = evaluate_predictions(
        train=train,
        test=test,
        p10=actual - 60,
        p50=actual,
        p90=actual + 60,
    )

    assert result["n_test"] == 2
    assert result["model_mae_min"] == 0
    assert result["coverage_p10_p90"] == 1
    assert result["b1_n"] == 2
    assert result["b0_n"] == 2


def test_promotion_requires_beating_b1_and_the_champion() -> None:
    assert should_promote(challenger_mae=3.0, champion_mae=None, b1_mae=3.65)
    assert not should_promote(challenger_mae=3.7, champion_mae=None, b1_mae=3.65)
    assert not should_promote(challenger_mae=3.2, champion_mae=3.0, b1_mae=3.65)
    assert should_promote(challenger_mae=2.8, champion_mae=3.0, b1_mae=3.65)
    assert not should_promote(challenger_mae=1.0, champion_mae=None, b1_mae=None)
