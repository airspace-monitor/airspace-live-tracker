from datetime import UTC, datetime, timedelta

import pytest

from orchestrator.dq import (
    flight_lists_day,
    grade,
    percentile,
    project_credits,
    slot_coverage,
    snapshot_gap,
    window_slots,
)

START = datetime(2026, 11, 29, 9, 15, tzinfo=UTC)  # on the 90 s grid
END = START + timedelta(hours=1)


def at(seconds: float) -> datetime:
    return START + timedelta(seconds=seconds)


def test_grade_thresholds() -> None:
    assert grade("x", 50, warn=120, fail=300).status == "pass"
    assert grade("x", 121, warn=120, fail=300).status == "warn"
    r = grade("x", 301, warn=120, fail=300)
    assert (r.status, r.threshold) == ("fail", 300)
    assert grade("x", 0.9, warn=0.95, fail=0.8, below=True).status == "warn"
    assert grade("x", 0.7, warn=0.95, fail=0.8, below=True).status == "fail"
    assert grade("x", None, warn=1).status == "pass"


def test_an_hour_has_40_slots() -> None:
    assert len(window_slots(START, END)) == 40
    # Off the grid: still 40, starting with the slot that holds the window start.
    slots = window_slots(at(10), at(3610))
    assert (len(slots), slots[0]) == (40, START)


def test_slot_coverage_counts_each_slot_once() -> None:
    ok = [at(90 * i + 5) for i in range(36)] + [at(5)]  # 36 slots, one with two requests
    r = slot_coverage(ok, START, END)
    assert (r.value, r.status) == (0.9, "warn")
    assert slot_coverage([], START, END).status == "fail"


def test_snapshot_gap_includes_the_window_edges() -> None:
    snaps = [at(90 * i) for i in range(40)]
    assert snapshot_gap(snaps, at(-90), START, END).value == 90
    # The collector stops at :30; the gap runs to the window end.
    r = snapshot_gap([at(0), at(90), at(600)], at(-90), START, END)
    assert (r.value, r.status) == (3000, "fail")
    assert snapshot_gap([], None, START, END).value == 3600


def test_percentile_matches_percentile_cont() -> None:
    assert percentile([1, 2, 3, 4], 0.5) == 2.5
    assert percentile(list(range(1, 21)), 0.95) == pytest.approx(19.05)
    assert percentile([], 0.95) is None


def test_credits_projection_from_the_last_reset() -> None:
    reset = datetime(2026, 11, 28, 16, 10, tzinfo=UTC)
    # 4 credits per 90 s request since the reset at 4000, i.e. 160 per hour.
    history = [(reset - timedelta(minutes=3), 180), (reset - timedelta(seconds=90), 176)]
    t, credits = reset, 4000
    while t < END:
        history.append((t, credits))
        t += timedelta(seconds=90)
        credits -= 4
    left, details = project_credits(history, START, END)
    hours = (datetime(2026, 11, 29, 16, 10, tzinfo=UTC) - END).total_seconds() / 3600
    assert details["next_reset"] == "2026-11-29T16:10:00+00:00"
    assert left == pytest.approx(history[-1][1] - 160 * hours)  # 4 credits every 90 s


def test_credits_without_a_reset_have_no_projection() -> None:
    assert project_credits([(at(0), 100), (at(90), 96)], START, END)[0] is None
    assert project_credits([], START, END)[0] is None


def test_flight_lists_are_checked_in_the_window_containing_19_00() -> None:
    s = datetime(2026, 11, 29, 18, 20, tzinfo=UTC)
    assert flight_lists_day(s, s + timedelta(hours=1)) == datetime(2026, 11, 28, tzinfo=UTC)
    assert flight_lists_day(START, END) is None
    s = datetime(2026, 11, 29, 19, 0, tzinfo=UTC)
    assert flight_lists_day(s, s + timedelta(hours=1)) is not None
    assert flight_lists_day(s - timedelta(hours=1), s) is None


def test_eco_mode_checks_every_3_hours_over_3_hours() -> None:
    from orchestrator.dq import scheduled_window

    tick = datetime(2026, 11, 30, 19, 20, tzinfo=UTC)
    assert scheduled_window(tick, "normal") == (tick - timedelta(hours=1), tick)
    assert scheduled_window(tick, "eco") == (tick - timedelta(hours=3), tick)
    assert scheduled_window(tick.replace(hour=20), "eco") is None
    assert scheduled_window(tick.replace(hour=21), "eco") is None
    # The 19:20 eco run still contains 19:00, so the flight lists are checked.
    assert flight_lists_day(*scheduled_window(tick, "eco")) is not None


def test_slot_coverage_over_3_hours_has_120_slots() -> None:
    assert len(window_slots(START, START + timedelta(hours=3))) == 120


def test_credit_rate_uses_the_window_length() -> None:
    reset = START - timedelta(hours=10)
    history = [(reset - timedelta(seconds=90), 10), (reset, 4000)]
    t, credits = reset + timedelta(seconds=90), 3996
    while t < START + timedelta(hours=3):
        history.append((t, credits))
        t += timedelta(seconds=90)
        credits -= 4
    one_h, _ = project_credits(history, START + timedelta(hours=2), START + timedelta(hours=3))
    three_h, _ = project_credits(history, START, START + timedelta(hours=3))
    assert one_h == pytest.approx(three_h, rel=0.02)  # same 160/h rate either way


def test_leaving_eco_mode_checks_the_hours_since_the_last_run() -> None:
    from orchestrator.dq import scheduled_window

    tick = datetime(2026, 11, 30, 7, 20, tzinfo=UTC)
    last_eco_end = datetime(2026, 11, 30, 4, 20, tzinfo=UTC)
    assert scheduled_window(tick, "normal", last_eco_end) == (last_eco_end, tick)
    # An ordinary hourly run, and a last run more than 3 h back, keep the 1 h window.
    hour = tick - timedelta(hours=1)
    assert scheduled_window(tick, "normal", hour) == (hour, tick)
    assert scheduled_window(tick, "normal", tick - timedelta(hours=5)) == (hour, tick)
    assert scheduled_window(tick, "normal", None) == (hour, tick)
