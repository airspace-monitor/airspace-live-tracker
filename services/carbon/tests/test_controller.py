from datetime import UTC, datetime, timedelta

import pytest

from carbon.controller import (
    ModeMachine,
    classify,
    energy_kwh,
    p95,
    parse_cpu,
    service_cpu,
)

T0 = datetime(2026, 11, 30, 17, 0, tzinfo=UTC)


def at(minutes: float) -> datetime:
    return T0 + timedelta(minutes=minutes)


def test_classes() -> None:
    assert [classify(v) for v in (150, 200, 350, 351)] == ["green", "normal", "normal", "dirty"]


def test_eco_only_after_10_minutes_dirty() -> None:
    m = ModeMachine()
    assert [m.feed(at(i), 420) for i in range(10)] == [None] * 10
    assert m.feed(at(10), 420) == "eco"
    assert m.mode == "eco"


def test_a_short_dirty_spell_does_not_flap() -> None:
    m = ModeMachine()
    for i in range(9):
        m.feed(at(i), 420)
    assert m.feed(at(9), 300) is None  # back to normal before 10 min: the clock resets
    assert all(m.feed(at(10 + i), 420) is None for i in range(10))
    assert m.feed(at(20), 420) == "eco"


def test_back_to_normal_after_10_minutes_not_dirty() -> None:
    m = ModeMachine("eco")
    assert m.feed(at(0), 340) is None
    assert m.feed(at(5), 150) is None  # green and normal both count as not dirty
    assert m.feed(at(10), 300) == "normal"


def test_p95() -> None:
    assert p95([]) is None
    assert p95([float(i) for i in range(1, 101)]) == 95.0
    assert p95([120.0]) == 120.0


@pytest.mark.parametrize(
    ("quantity", "cores"),
    [("250m", 0.25), ("1", 1.0), ("123456789n", 0.123456789), ("500u", 0.0005)],
)
def test_parse_cpu(quantity: str, cores: float) -> None:
    assert parse_cpu(quantity) == pytest.approx(cores)


def test_service_cpu_sums_containers_per_app() -> None:
    metrics = {"items": [
        {"metadata": {"name": "public-api-a"}, "containers": [{"usage": {"cpu": "100m"}}]},
        {"metadata": {"name": "public-api-b"}, "containers": [{"usage": {"cpu": "50m"}}]},
        {"metadata": {"name": "db-0"}, "containers": [{"usage": {"cpu": "200m"}},
                                                       {"usage": {"cpu": "10m"}}]},
        {"metadata": {"name": "gone"}, "containers": [{"usage": {"cpu": "1"}}]},
    ]}  # fmt: skip
    apps = {"public-api-a": "public-api", "public-api-b": "public-api", "db-0": "db"}
    assert service_cpu(metrics, apps) == pytest.approx({"public-api": 0.15, "db": 0.21})


def test_energy_of_one_core_for_an_hour() -> None:
    assert energy_kwh(1.0, 3.125, timedelta(hours=1)) == pytest.approx(0.003125)


def test_request_deltas() -> None:
    from carbon.controller import Count, request_deltas

    start = "2026-11-30T10:00:00+00:00"
    previous = {"api-a": Count(start, 100), "api-b": Count(start, 40), "ing-a": Count(start, 7)}
    since = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)
    current = {
        "api-a": ("public-api", Count(start, 160)),  # +60
        "api-b": ("public-api", Count(start, 55)),  # +15
        "api-c": ("public-api", Count("2026-11-30T12:02:00+00:00", 9)),  # started since: +9
        "ing-a": (
            "ingest-api",
            Count("2026-11-30T09:00:00+00:00", 3),
        ),  # restart: unknown
    }
    assert request_deltas(previous, current, since) == {"public-api": 84, "ingest-api": None}


def test_the_first_reading_has_no_deltas() -> None:
    from carbon.controller import Count, request_deltas

    current = {"api-a": ("public-api", Count("2026-11-30T10:00:00+00:00", 100))}
    assert request_deltas({}, current, None) == {"public-api": None}
