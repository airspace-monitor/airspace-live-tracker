from datetime import UTC, datetime, timedelta

from orchestrator.flights import Point
from orchestrator.rebuild import TICK, aircraft_range, split_points

T0 = datetime(2026, 10, 29, 8, 0, tzinfo=UTC)


def at(minutes: float) -> datetime:
    return T0 + timedelta(minutes=minutes)


def point(minutes: float) -> Point:
    return Point(at(minutes), "AUA1", at(minutes), 48.0, 16.0, 3000.0, None, False)


def test_an_aircraft_without_deleted_flights_uses_the_window() -> None:
    assert aircraft_range(at(5), at(15), []) == (at(5), at(15))


def test_deleted_flights_widen_the_range_to_their_ends() -> None:
    lo, hi = aircraft_range(at(5), at(15), [(at(0), at(10)), (at(12), at(40))])
    assert (lo, hi) == (at(0), at(40) + TICK)


def test_points_split_into_context_and_range() -> None:
    pts = [point(m) for m in (0, 3, 6, 9, 15)]
    context, new = split_points(pts, at(4), at(15))
    assert context == point(3)
    assert new == [point(6), point(9)]  # hi is exclusive


def test_no_context_when_the_range_starts_at_the_first_point() -> None:
    context, new = split_points([point(0), point(1)], at(0), at(2))
    assert context is None and len(new) == 2
