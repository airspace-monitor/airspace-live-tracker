from datetime import UTC, datetime, time, timedelta

import pytest
from dagster import DagsterInstance, build_sensor_context

from orchestrator import carbon_sensor
from orchestrator.carbon_sensor import carbon_deferral_sensor, last_tick, should_launch
from orchestrator.definitions import defs

NOW = datetime(2026, 11, 30, 5, 10, tzinfo=UTC)
DEADLINE = datetime(2026, 11, 30, 16, 0, tzinfo=UTC)  # backup: 04:00 + 12 h


def hourly(start_hour: int, values: list[float]) -> list[tuple[datetime, float]]:
    base = NOW.replace(hour=start_hour, minute=0)
    return [(base + timedelta(hours=i), v) for i, v in enumerate(values)]


def test_last_tick_is_today_or_yesterday() -> None:
    assert last_tick(NOW, time(4, 0)) == datetime(2026, 11, 30, 4, 0, tzinfo=UTC)
    assert last_tick(NOW, time(8, 30)) == datetime(2026, 11, 29, 8, 30, tzinfo=UTC)
    assert last_tick(NOW.replace(hour=4, minute=0), time(4, 0)) == NOW.replace(hour=4, minute=0)


def test_green_launches_at_once() -> None:
    assert should_launch(NOW, DEADLINE, 180, hourly(6, [100] * 8)) == (True, "green")


def test_waits_for_a_greener_hour_before_the_forced_start() -> None:
    launch, reason = should_launch(NOW, DEADLINE, 380, hourly(6, [400, 300, 250, 260, 290]))
    assert not launch and "08:00" in reason


def test_launches_in_the_greenest_hour_left() -> None:
    assert should_launch(NOW, DEADLINE, 240, hourly(6, [250, 300, 260])) == (True, "greenest_hour")


def test_hours_after_the_forced_start_do_not_count() -> None:
    # 15:00 is greener but after 14:00 (deadline - 2 h), when the run starts anyway.
    forecast = hourly(6, [300] * 8) + hourly(15, [120])
    assert should_launch(NOW, DEADLINE, 300, forecast) == (True, "greenest_hour")


def test_the_deadline_forces_a_launch_even_without_a_signal() -> None:
    late = DEADLINE - timedelta(hours=2)
    assert should_launch(late, DEADLINE, None, []) == (True, "deadline")
    launch, reason = should_launch(NOW, DEADLINE, None, [])
    assert not launch and "14:00" in reason


@pytest.fixture
def signal(monkeypatch: pytest.MonkeyPatch):
    def set_signal(current: float, forecast: list[float] | None = None, fail: bool = False):
        def fetch(base_url: str, until: datetime, now: datetime):
            if fail:
                raise OSError("connection refused")
            start = now.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
            return current, [(start + timedelta(hours=i), v) for i, v in enumerate(forecast or [])]

        monkeypatch.setattr(carbon_sensor, "fetch_signal", fetch)

    monkeypatch.setenv("JOBS_PASSWORD", "x")
    return set_signal


def evaluate(cursor: datetime):
    with DagsterInstance.ephemeral() as instance:
        ctx = build_sensor_context(instance=instance, cursor=cursor.isoformat(), definitions=defs)
        return carbon_deferral_sensor(ctx)


def test_a_green_signal_launches_every_pending_tick(signal) -> None:
    signal(150)
    result = evaluate(datetime(2026, 1, 1, tzinfo=UTC))
    jobs = sorted(r.job_name for r in result.run_requests)
    assert jobs == ["backup", "baseline_recompute", "routes_refresh"]
    baseline = next(r for r in result.run_requests if r.job_name == "baseline_recompute")
    nominal = baseline.tags["carbon/nominal_at"]
    assert baseline.run_key == f"baseline_recompute:{nominal}"
    config = baseline.run_config["ops"]["baseline_recompute_op"]["config"]
    assert config["window_end"] == datetime.fromisoformat(nominal).replace(hour=0).isoformat()


def test_a_dirty_signal_with_greener_hours_ahead_waits(signal) -> None:
    signal(420, [300] * 48)
    result = evaluate(datetime(2026, 1, 1, tzinfo=UTC))
    # Only runs whose forced start has passed launch; the rest wait.
    assert all(r.tags["carbon/reason"] == "deadline" for r in result.run_requests)


def test_ticks_before_the_first_evaluation_are_left_alone(signal) -> None:
    signal(150)
    result = evaluate(datetime.now(UTC) + timedelta(minutes=1))
    assert not result.run_requests
