from datetime import UTC, datetime, timedelta

import pytest

from orchestrator.events_rebuild import rebuild_events

T0 = datetime(2026, 10, 29, 8, 0, tzinfo=UTC)


@pytest.mark.parametrize("end", [T0, T0 - timedelta(minutes=1), T0 + timedelta(days=7, seconds=1)])
def test_bad_windows_are_refused_before_touching_the_database(end: datetime) -> None:
    with pytest.raises(ValueError):
        rebuild_events(None, T0, end)  # type: ignore[arg-type]
