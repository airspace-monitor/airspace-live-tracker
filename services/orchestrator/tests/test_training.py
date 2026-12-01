from datetime import UTC, datetime

from orchestrator.training import training_window


def test_training_window_is_the_35_days_before_the_sunday_tick() -> None:
    tick = datetime(2026, 12, 6, 3, 0, tzinfo=UTC)

    assert training_window(tick) == (
        datetime(2026, 11, 1, 0, 0, tzinfo=UTC),
        datetime(2026, 12, 6, 0, 0, tzinfo=UTC),
    )


def test_training_window_normalizes_to_utc_midnight() -> None:
    tick = datetime(2026, 12, 6, 5, 0, tzinfo=UTC)

    assert training_window(tick)[1] == datetime(2026, 12, 6, 0, 0, tzinfo=UTC)
