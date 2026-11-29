from datetime import UTC, datetime

from ml.destination.evaluate import (
    Airport,
    DestinationCase,
    TrackPoint,
    accuracy,
    nearest_airport,
    progress_point,
)

T0 = datetime(2026, 11, 20, 10, 0, tzinfo=UTC)


def airport(icao: str, lat: float, lon: float, type_: str = "large_airport") -> Airport:
    return Airport(icao, lat, lon, type_)


def point(minutes: int, lat: float, lon: float, track: float | None = 90) -> TrackPoint:
    return TrackPoint(T0.replace(minute=minutes), lat, lon, track)


def test_progress_point_is_the_first_point_at_or_after_the_fraction() -> None:
    case = DestinationCase(
        flight_id="f",
        arr_icao="LOWW",
        first_seen=T0,
        last_seen=T0.replace(minute=10),
        points=(point(0, 48, 16), point(5, 47, 17), point(10, 46, 18)),
        predictions={},
    )

    assert progress_point(case, 0.25) == point(5, 47, 17)
    assert progress_point(case, 0.0) == point(0, 48, 16)


def test_nearest_airport_uses_the_track_corridor_and_large_medium_airports() -> None:
    east = airport("EAST", 48.0, 17.0)
    behind = airport("BEHIND", 48.0, 15.0)
    small = airport("SMALL", 48.0, 17.1, "small_airport")

    assert nearest_airport(point(0, 48.0, 16.0), [east, behind, small]) == east
    assert nearest_airport(point(0, 48.0, 16.0, track=270), [east, behind]) == behind
    assert nearest_airport(point(0, 48.0, 16.0, track=None), [east]) is None


def test_accuracy_counts_top1_top3_and_baseline() -> None:
    loww = airport("LOWW", 48.1, 16.6)
    lhbp = airport("LHBP", 47.4, 19.2)
    cases = (
        DestinationCase(
            flight_id="f1",
            arr_icao="LOWW",
            first_seen=T0,
            last_seen=T0.replace(minute=10),
            points=(
                point(0, 48.0, 16.0),
                point(1, 48.05, 16.2),
                point(10, 48.1, 16.6),
            ),
            predictions={0.1: ("LOWW", "LHBP"), 0.5: ("LHBP", "LOWW"), 0.9: ("LHBP",)},
        ),
    )

    result = {item.fraction: item for item in accuracy(cases, [loww, lhbp])}

    assert result[0.1].top1 == 1
    assert result[0.5].top1 == 0
    assert result[0.5].top3 == 1
    assert result[0.1].baseline == 1
