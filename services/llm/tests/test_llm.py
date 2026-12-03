import json
from pathlib import Path

import httpx
import pytest

from llm.briefing import check_numbers, generate_briefing
from llm.chat import QueryResult, answer_question
from llm.client import Completion, LLMError, OpenAICompatClient, ToolCall
from llm.sql_guard import SqlGuardError, validate_sql, wrap_limit


def test_openai_compat_client_parses_content_and_tool_calls() -> None:
    seen: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["auth"] = request.headers.get("Authorization")
        seen["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "model": "llama-3.3-70b-versatile",
                "choices": [
                    {
                        "message": {
                            "content": "",
                            "tool_calls": [
                                {
                                    "id": "call_1",
                                    "type": "function",
                                    "function": {
                                        "name": "run_sql",
                                        "arguments": json.dumps(
                                            {"sql": "SELECT count(*) FROM llm.v_live_aircraft"}
                                        ),
                                    },
                                }
                            ],
                        }
                    }
                ],
                "usage": {"prompt_tokens": 120, "completion_tokens": 25},
            },
        )

    client = OpenAICompatClient(
        base_url="https://api.groq.com/openai/v1",
        api_key="test-key",
        transport=httpx.MockTransport(handler),
    )
    res = client.complete(
        model="llama-3.3-70b-versatile",
        messages=[{"role": "user", "content": "hi"}],
    )

    assert seen["url"] == "https://api.groq.com/openai/v1/chat/completions"
    assert seen["auth"] == "Bearer test-key"
    assert res.input_tokens == 120
    assert res.output_tokens == 25
    assert len(res.tool_calls) == 1
    assert res.tool_calls[0].name == "run_sql"
    assert "llm.v_live_aircraft" in res.tool_calls[0].arguments["sql"]


def test_openai_compat_client_raises_on_http_error() -> None:
    transport = httpx.MockTransport(lambda _: httpx.Response(429, text="rate limited"))
    client = OpenAICompatClient(
        base_url="https://api.groq.com/openai/v1", api_key="k", transport=transport
    )
    with pytest.raises(LLMError, match="HTTP 429"):
        client.complete(model="m", messages=[{"role": "user", "content": "hi"}])


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT count(*) FROM llm.v_live_aircraft WHERE NOT on_ground",
        "WITH top AS (SELECT airline_name, count(*) AS n FROM llm.v_flights GROUP BY 1) "
        "SELECT airline_name, n FROM top ORDER BY n DESC LIMIT 5",
        "SELECT station, round(avg(wind_speed_ms)::numeric, 1) FROM llm.v_weather GROUP BY 1",
        "SELECT hour, sum(avg_aircraft) FROM llm.v_traffic_hourly "
        "WHERE hour >= date_trunc('hour', now()) - interval '6 hours' GROUP BY 1",
        "SELECT callsign, row_number() OVER (ORDER BY eta_p50) AS rk FROM llm.v_arrivals",
    ],
)
def test_sql_guard_allows_safe_curated_view_queries(sql: str) -> None:
    validated = validate_sql(sql)
    wrapped = wrap_limit(validated, max_rows=200)
    assert wrapped.startswith("SELECT * FROM (")
    assert wrapped.endswith(") AS q LIMIT 200")


@pytest.mark.parametrize(
    "bad_sql",
    [
        "",
        "SELECT 1",
        "SELECT * FROM raw.state_vectors LIMIT 10",
        "SELECT * FROM ops.collectors",
        "SELECT * FROM llm.chat_log",
        "SELECT * FROM llm.briefings",
        "SELECT pg_sleep(5) FROM llm.v_weather",
        "SELECT set_config('statement_timeout', '0', false) FROM llm.v_weather",
        "SELECT dblink('host=evil', 'select 1') FROM llm.v_weather",
        "SELECT pg_read_file('/etc/passwd') FROM llm.v_weather",
        "SELECT * INTO temp_copy FROM llm.v_weather",
        "SELECT * FROM llm.v_weather FOR UPDATE",
        "DELETE FROM llm.v_events",
        "SELECT count(*) FROM llm.v_weather; DROP TABLE core.events",
    ],
)
def test_sql_guard_rejects_unsafe_queries(bad_sql: str) -> None:
    with pytest.raises(SqlGuardError):
        validate_sql(bad_sql)


def test_briefing_number_check_passes_valid_and_catches_hallucinations() -> None:
    facts = {
        "window": "2026-11-28T14:00Z/14:30Z",
        "aircraft_now": 9412,
        "vs_typical_pct": -4.1,
        "top_anomalies": [{"area": "near Munich (EDDM), Germany", "direction": "high", "z": 3.84}],
        "events": [{"kind": "go_around", "callsign": "AUA478", "ts": "14:12Z"}],
        "weather": {"LOWW": "IFR, wind 300° 11 m/s gusting 18 m/s"},
        "arrivals_next_hour": {"LOWW": 31, "LZIB": 3, "LHBP": 14},
        "data_quality": "pass",
    }
    good = (
        "Global traffic tracks 9,412 airborne aircraft (4.1% below typical). "
        "AUA478 executed a go-around at 14:12Z; FL100 over Munich (+3.8σ). "
        "Arrivals: 31 LOWW, 14 LHBP, 3 LZIB. LOWW wind 300° 11 m/s gusting 18 m/s."
    )
    ok, unmatched = check_numbers(good, facts)
    assert ok and unmatched == []

    bad = "Global traffic tracks 9,412 aircraft with 48 total Central Europe arrivals."
    ok_bad, unmatched_bad = check_numbers(bad, facts)
    assert not ok_bad
    assert "48" in unmatched_bad


def test_generate_briefing_runs_number_check() -> None:
    class _FakeClient:
        def complete(self, **kwargs: object) -> Completion:
            return Completion(
                content="Airspace tracks 5,000 airborne aircraft with 10 arrivals into LOWW.",
                model="test-model",
                input_tokens=100,
                output_tokens=20,
            )

    draft = generate_briefing(
        _FakeClient(),
        facts={"aircraft_now": 5000, "arrivals_next_hour": {"LOWW": 10}},
        model="test-model",
    )
    assert draft.number_check == "pass"
    assert draft.input_tokens == 100


def test_chat_recovers_from_guard_rejection_and_returns_rows() -> None:
    responses = iter(
        [
            Completion(
                content="",
                tool_calls=(ToolCall("c1", "run_sql", {"sql": "SELECT * FROM raw.state_vectors"}),),
                model="llama-3.3-70b-versatile",
            ),
            Completion(
                content="",
                tool_calls=(
                    ToolCall(
                        "c2",
                        "run_sql",
                        {
                            "sql": (
                                "SELECT count(*) AS n FROM llm.v_live_aircraft WHERE NOT on_ground"
                            )
                        },
                    ),
                ),
                model="llama-3.3-70b-versatile",
            ),
            Completion(
                content="There are **42** airborne aircraft right now.",
                model="llama-3.3-70b-versatile",
            ),
        ]
    )

    class _FakeClient:
        def complete(self, **kwargs: object) -> Completion:
            return next(responses)

    class _FakeRunner:
        def __init__(self) -> None:
            self.executed: list[str] = []

        def run_readonly(self, wrapped_sql: str) -> QueryResult:
            self.executed.append(wrapped_sql)
            return QueryResult(columns=("n",), rows=((42,),))

    runner = _FakeRunner()
    res = answer_question(
        _FakeClient(),
        runner,
        question="How many aircraft are airborne?",
        model="llama-3.3-70b-versatile",
        views_doc="mock views doc",
    )

    assert len(runner.executed) == 1
    assert res.sql == "SELECT count(*) AS n FROM llm.v_live_aircraft WHERE NOT on_ground"
    assert res.columns == ("n",)
    assert res.rows == ([42],)
    assert "42" in res.answer_md


def test_offline_eval_passes_all_golden_and_briefing_fixtures() -> None:
    import sys

    eval_dir = Path(__file__).resolve().parents[1] / "eval"
    sys.path.insert(0, str(eval_dir))
    try:
        from run_eval import DEFAULT_FIXTURES, DEFAULT_GOLDEN, run_offline

        report = run_offline(DEFAULT_GOLDEN, DEFAULT_FIXTURES)
    finally:
        sys.path.pop(0)

    assert report["passed"] is True
    assert report["golden_questions"] == 30
    assert report["reference_sql_valid"] == 30
    assert report["briefing_fixtures"] == 10
    assert report["briefing_failures"] == []


def test_check_numbers_rejects_empty_draft() -> None:
    ok, bad = check_numbers("   ", {"aircraft_now": 100})
    assert ok is False
    assert bad == ["<empty>"]


def test_check_numbers_handles_unicode_thousands_space_and_minus() -> None:
    ok, bad = check_numbers(
        "Tracking 9\u202f876 aircraft (\u201117.9\u202f% vs typical).",
        {"aircraft_now": 9876, "vs_typical_pct": -17.9},
    )
    assert ok is True
    assert bad == []
