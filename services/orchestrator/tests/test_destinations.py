from datetime import UTC, datetime, timedelta, timezone

from orchestrator.destinations import window_for_tick


def test_window_is_the_tick_in_utc() -> None:
    tick = datetime(2026, 11, 28, 12, 1, tzinfo=timezone(timedelta(hours=2)))

    assert window_for_tick(tick) == datetime(2026, 11, 28, 10, 1, tzinfo=UTC)
