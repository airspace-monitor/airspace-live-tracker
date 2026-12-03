from datetime import UTC, datetime

from ml.eta.baselines import EtaRow, b1_baseline, evaluate, last_full_week
from ml.eta.features import (
    angle_difference_deg,
    b0_seconds,
    b1_band,
    bearing_deg,
    distance_band,
    distance_km,
    height_above_airport_m,
    is_inbound_candidate,
    wind_component_ms,
)

T0 = datetime(2026, 11, 20, 10, 0, tzinfo=UTC)


def test_distance_and_bearing() -> None:
    assert distance_km(48.0, 16.0, 48.0, 16.0) == 0
    assert distance_km(0, 0, 0, 1) > 100
    assert 0 <= bearing_deg(48.0, 16.0, 48.1, 16.6) < 90
    assert angle_difference_deg(10, 350) == 20
    assert angle_difference_deg(350, 10) == -20


def test_distance_bands() -> None:
    assert distance_band(49.9) == "0-50"
    assert distance_band(50) == "50-150"
    assert distance_band(150) == "150-400"
    assert b1_band(49.9) == 1
    assert b1_band(50) == 2
    assert b1_band(150) == 6


def test_inbound_candidate_needs_track_radius_and_descent_or_low_altitude() -> None:
    assert is_inbound_candidate(
        on_ground=False,
        distance=100,
        track_deg=90,
        bearing=100,
        recent_vertical_rates=(0, -3, 1),
        baro_altitude_m=5000,
    )
    assert not is_inbound_candidate(
        on_ground=False,
        distance=401,
        track_deg=90,
        bearing=90,
        recent_vertical_rates=(-3,),
        baro_altitude_m=5000,
    )
    assert not is_inbound_candidate(
        on_ground=False,
        distance=100,
        track_deg=90,
        bearing=130,
        recent_vertical_rates=(-3,),
        baro_altitude_m=5000,
    )
    assert not is_inbound_candidate(
        on_ground=True,
        distance=100,
        track_deg=90,
        bearing=90,
        recent_vertical_rates=(-3,),
        baro_altitude_m=5000,
    )
    # Low altitude far from the airport (e.g. landing at another airport) is rejected.
    assert not is_inbound_candidate(
        on_ground=False,
        distance=100,
        track_deg=90,
        bearing=90,
        recent_vertical_rates=(-3,),
        baro_altitude_m=800,
    )
    # Low altitude inside 50 km (final approach) is allowed.
    assert is_inbound_candidate(
        on_ground=False,
        distance=20,
        track_deg=90,
        bearing=90,
        recent_vertical_rates=(-3,),
        baro_altitude_m=800,
    )


def test_height_qnh_and_wind_component() -> None:
    assert (
        height_above_airport_m(
            baro_altitude_m=1000,
            geo_altitude_m=None,
            airport_elevation_m=200,
            qnh_hpa=1013.25,
        )
        == 800
    )
    assert (
        height_above_airport_m(
            baro_altitude_m=None,
            geo_altitude_m=900,
            airport_elevation_m=200,
        )
        == 700
    )
    assert wind_component_ms(wind_dir_deg=0, wind_speed_ms=10, runway_heading_deg=0) == 10
    assert wind_component_ms(wind_dir_deg=180, wind_speed_ms=10, runway_heading_deg=0) == -10


def test_b0_uses_distance_over_speed() -> None:
    assert b0_seconds(100, 50) == 2000
    assert b0_seconds(100, 0) is None
    assert b0_seconds(100, None) is None


def test_b1_is_the_median_per_airport_and_25_km_band() -> None:
    rows = [
        EtaRow("f1", "LOWW", T0, T0.replace(minute=5), 10, 50),
        EtaRow("f2", "LOWW", T0, T0.replace(minute=7), 15, 50),
        EtaRow("f3", "LOWW", T0, T0.replace(minute=9), 24, 50),
    ]
    baseline = b1_baseline(rows)
    assert baseline.by_band[("LOWW", 0)] == 420
    assert baseline.by_airport["LOWW"] == 420


def test_b1_falls_back_to_the_airport_median_for_an_unseen_band() -> None:
    rows = [EtaRow("f1", "LOWW", T0, T0.replace(minute=5), 10, 50)]
    baseline = b1_baseline(rows)
    unseen = EtaRow("f2", "LOWW", T0, T0.replace(minute=9), 390, 50)

    assert baseline.predict(unseen) == 300


def test_last_full_week_is_the_previous_monday_to_monday() -> None:
    start, end = last_full_week(datetime(2026, 11, 29, 15, 0, tzinfo=UTC))
    assert start == datetime(2026, 11, 16, tzinfo=UTC)
    assert end == datetime(2026, 11, 23, tzinfo=UTC)


def test_evaluate_learns_b1_only_from_the_train_window() -> None:
    rows = [
        EtaRow("train", "LOWW", T0, T0.replace(minute=6), 20, 50),
        EtaRow("test", "LOWW", T0.replace(day=23), T0.replace(day=23, minute=8), 20, 50),
    ]
    result = evaluate(rows, holdout_start=datetime(2026, 11, 23, tzinfo=UTC))

    assert result["train_rows"] == 1
    assert result["test_rows"] == 1
    assert result["b0_n"] == 1
    assert result["b1_n"] == 1
    assert result["b1_mae_min"] == 2  # train median 6 min vs test 8 min


def test_evaluate_excludes_rows_after_the_holdout_end() -> None:
    rows = [
        EtaRow("train", "LOWW", T0, T0.replace(minute=6), 20, 50),
        EtaRow("test", "LOWW", T0.replace(day=23), T0.replace(day=23, minute=8), 20, 50),
        EtaRow("after", "LOWW", T0.replace(day=25), T0.replace(day=25, minute=8), 20, 50),
    ]
    result = evaluate(
        rows,
        holdout_start=datetime(2026, 11, 23, tzinfo=UTC),
        holdout_end=datetime(2026, 11, 24, tzinfo=UTC),
    )

    assert result["test_rows"] == 1
    assert result["b1_n"] == 1
