from datetime import UTC, datetime
from typing import Any

from fastapi.testclient import TestClient

from api.app import build_app
from api.models import BriefingRow
from llm.chat import QueryResult
from llm.client import Completion, ToolCall


class _FakeNotifier:
    def listen(self, stop: object):
        return iter(())


class _FakeStore:
    def __init__(
        self,
        *,
        briefing: BriefingRow | None = None,
        chat_today: int = 0,
    ) -> None:
        self._briefing = briefing
        self._chat_today = chat_today
        self.logged: list[dict[str, Any]] = []

    def latest_briefing(self) -> BriefingRow | None:
        return self._briefing

    def chat_count_today(self) -> int:
        return self._chat_today

    def log_chat(self, **kwargs: Any) -> None:
        self.logged.append(kwargs)
        self._chat_today += 1


class _FakeRunner:
    def run_readonly(self, wrapped_sql: str) -> QueryResult:
        return QueryResult(columns=("airline_name", "arrivals"), rows=(("Austrian Airlines", 214),))


class _FakeClient:
    def __init__(self) -> None:
        self.calls = 0

    def complete(self, **kwargs: Any) -> Completion:
        self.calls += 1
        if self.calls % 2 == 1:
            return Completion(
                content="",
                tool_calls=(
                    ToolCall(
                        f"call_{self.calls}",
                        "run_sql",
                        {
                            "sql": "SELECT airline_name, count(*) AS arrivals "
                            "FROM llm.v_flights WHERE arr_icao = 'LOWW' GROUP BY 1 LIMIT 1"
                        },
                    ),
                ),
                model="llama-3.3-70b-versatile",
            )
        return Completion(
            content="**Austrian Airlines** had 214 arrivals into LOWW.",
            model="llama-3.3-70b-versatile",
        )


def test_briefing_latest_returns_404_when_empty() -> None:
    app = build_app(_FakeStore(), _FakeNotifier())  # type: ignore[arg-type]
    res = TestClient(app).get("/api/v1/briefing/latest")
    assert res.status_code == 404
    assert res.json()["error"]["code"] == "briefing_not_found"


def test_briefing_latest_returns_passing_briefing_and_next_at() -> None:
    store = _FakeStore(
        briefing=BriefingRow(
            generated_at=datetime(2026, 12, 3, 14, 1, 10, tzinfo=UTC),
            window_end=datetime(2026, 12, 3, 14, 0, 0, tzinfo=UTC),
            model="llama-3.3-70b-versatile",
            content_md="Traffic tracks 9,000 airborne aircraft.",
        )
    )
    app = build_app(store, _FakeNotifier())  # type: ignore[arg-type]
    res = TestClient(app).get("/api/v1/briefing/latest")
    assert res.status_code == 200
    body = res.json()
    assert body["model"] == "llama-3.3-70b-versatile"
    assert body["window_end"] == "2026-12-03T14:00:00Z"
    assert body["next_at"] == "2026-12-03T14:31:00Z"
    assert "9,000" in body["content_md"]


def test_chat_validates_question_and_handles_unconfigured_llm() -> None:
    app = build_app(_FakeStore(), _FakeNotifier())  # type: ignore[arg-type]
    client = TestClient(app)

    assert client.post("/api/v1/chat", json={"question": "   "}).status_code == 422
    too_long = client.post("/api/v1/chat", json={"question": "a" * 501})
    assert too_long.status_code == 422
    assert too_long.json()["error"]["code"] == "question_too_long"

    unconfigured = client.post("/api/v1/chat", json={"question": "How busy is it?"})
    assert unconfigured.status_code == 503
    assert unconfigured.json()["error"]["code"] == "chat_unavailable"


def test_chat_executes_guarded_sql_logs_and_enforces_limits() -> None:
    store = _FakeStore(chat_today=0)
    app = build_app(
        store,  # type: ignore[arg-type]
        _FakeNotifier(),  # type: ignore[arg-type]
        chat_client=_FakeClient(),
        sql_runner=_FakeRunner(),
        chat_per_ip_per_hour=2,
        chat_daily_cap=3,
        views_doc="mock views",
    )
    client = TestClient(app)

    r1 = client.post(
        "/api/v1/chat",
        json={"question": "Top airline into Vienna?"},
        headers={"CF-Connecting-IP": "1.2.3.4"},
    )
    assert r1.status_code == 200
    body = r1.json()
    assert body["columns"] == ["airline_name", "arrivals"]
    assert body["rows"] == [["Austrian Airlines", 214]]
    assert "llm.v_flights" in body["sql"]
    assert "Austrian Airlines" in body["answer_md"]
    assert len(store.logged) == 1

    # 2nd request from same IP succeeds; 3rd hits per-IP rolling hour limit.
    assert (
        client.post(
            "/api/v1/chat",
            json={"question": "Again?"},
            headers={"CF-Connecting-IP": "1.2.3.4"},
        ).status_code
        == 200
    )
    r3 = client.post(
        "/api/v1/chat",
        json={"question": "Third?"},
        headers={"CF-Connecting-IP": "1.2.3.4"},
    )
    assert r3.status_code == 429
    assert r3.json()["error"]["code"] == "rate_limited"
    assert "Retry-After" in r3.headers

    # Different IP succeeds for #3, then hits global daily cap (3).
    assert (
        client.post(
            "/api/v1/chat",
            json={"question": "Other IP"},
            headers={"CF-Connecting-IP": "5.6.7.8"},
        ).status_code
        == 200
    )
    r_cap = client.post(
        "/api/v1/chat",
        json={"question": "Over daily cap"},
        headers={"CF-Connecting-IP": "9.9.9.9"},
    )
    assert r_cap.status_code == 429
    assert r_cap.json()["error"]["code"] == "daily_cap_reached"
