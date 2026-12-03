from datetime import UTC, datetime

from llm.client import Completion
from orchestrator.briefing import run_briefing, window_for_tick


def test_window_for_tick_returns_previous_60_min_window() -> None:
    tick = datetime(2026, 12, 3, 14, 1, tzinfo=UTC)
    assert window_for_tick(tick) == (
        datetime(2026, 12, 3, 13, 0, tzinfo=UTC),
        datetime(2026, 12, 3, 14, 0, tzinfo=UTC),
    )


def test_window_for_tick_runs_every_2_hours_in_eco_mode() -> None:
    # Odd hours are skipped in eco mode; even hours run over the preceding 120 minutes (ADR-0006).
    assert window_for_tick(datetime(2026, 12, 3, 15, 1, tzinfo=UTC), mode="eco") is None
    assert window_for_tick(datetime(2026, 12, 3, 16, 1, tzinfo=UTC), mode="eco") == (
        datetime(2026, 12, 3, 14, 0, tzinfo=UTC),
        datetime(2026, 12, 3, 16, 0, tzinfo=UTC),
    )


def test_run_briefing_extracts_generates_and_upserts(monkeypatch) -> None:
    facts = {
        "window": "2026-12-03T14:00Z/14:30Z",
        "aircraft_now": 8200,
        "vs_typical_pct": 1.5,
        "top_anomalies": [],
        "events": [],
        "weather": {"LOWW": "VFR"},
        "arrivals_next_hour": {"LOWW": 12, "LZIB": 1, "LHBP": 7},
        "data_quality": "pass",
    }
    monkeypatch.setattr("orchestrator.briefing.extract_facts", lambda *a, **kw: facts)

    executed: list[tuple[str, object]] = []

    class _FakeConn:
        def execute(self, sql: str, params: object = None) -> None:
            executed.append((sql, params))

    class _FakeClient:
        def complete(self, **kwargs: object) -> Completion:
            return Completion(
                content=(
                    "Airspace tracks 8,200 airborne aircraft (+1.5%). "
                    "Arrivals: 12 LOWW, 7 LHBP, 1 LZIB."
                ),
                model="llama-3.3-70b-versatile",
                input_tokens=200,
                output_tokens=30,
            )

    draft = run_briefing(
        _FakeConn(),  # type: ignore[arg-type]
        _FakeClient(),
        window_start=datetime(2026, 12, 3, 14, 0, tzinfo=UTC),
        window_end=datetime(2026, 12, 3, 14, 30, tzinfo=UTC),
        model="llama-3.3-70b-versatile",
    )

    assert draft.number_check == "pass"
    assert len(executed) == 1
    assert "INSERT INTO llm.briefings" in executed[0][0]
