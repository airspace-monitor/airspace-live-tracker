"""Guarded text-to-SQL chat orchestrator (docs/07-llm.md#2--chat-text-to-sql)."""

from __future__ import annotations

import json
import time
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from importlib import resources
from pathlib import Path
from typing import Any, Protocol
from uuid import UUID

from llm.client import LLMClient
from llm.sql_guard import SqlGuardError, validate_sql, wrap_limit

CHAT_PROMPT_VERSION = "chat_v1"
MAX_TOOL_CALLS = 3
MAX_ROWS_RETURNED = 200
MAX_ROWS_SHOWN_TO_MODEL = 50
STATEMENT_TIMEOUT_MS = 5000

RUN_SQL_TOOL: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "run_sql",
        "description": (
            "Execute a read-only PostgreSQL SELECT query against the curated llm.v_* views "
            "and return columns and up to 50 sample rows."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "sql": {
                    "type": "string",
                    "description": (
                        "Single PostgreSQL SELECT statement referencing only llm.v_* views."
                    ),
                }
            },
            "required": ["sql"],
        },
    },
}


@dataclass(frozen=True, slots=True)
class QueryResult:
    columns: tuple[str, ...]
    rows: tuple[tuple[Any, ...], ...]


class SqlRunner(Protocol):
    """Executes a guarded SQL statement in a read-only transaction with a 5 s timeout."""

    def run_readonly(self, wrapped_sql: str) -> QueryResult: ...


@dataclass(frozen=True, slots=True)
class ChatResult:
    answer_md: str
    sql: str | None
    columns: tuple[str, ...]
    rows: tuple[list[Any], ...]
    latency_ms: int
    model: str
    error: str | None = None


def load_views_catalogue(path: Path | None = None) -> str:
    """Locate and read `db/llm_views.md` from an explicit path, container `/app`, or repo root."""
    candidates: list[Path] = []
    if path is not None:
        candidates.append(path)
    candidates.extend(
        [
            Path("/app/db/llm_views.md"),
            Path("db/llm_views.md"),
            Path(__file__).resolve().parents[4] / "db" / "llm_views.md",
        ]
    )
    for candidate in candidates:
        if candidate.is_file():
            return candidate.read_text(encoding="utf-8")
    raise FileNotFoundError(f"Could not find db/llm_views.md in {candidates}")


def load_chat_system_prompt(views_doc: str) -> str:
    template = (
        resources.files("llm.prompts")
        .joinpath(f"{CHAT_PROMPT_VERSION}.md")
        .read_text(encoding="utf-8")
    )
    return template.format(views_doc=views_doc)


def json_safe(value: Any) -> Any:
    """Convert PostgreSQL Python values (datetime, Decimal, UUID, etc.) to JSON-safe primitives."""
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, (list, tuple)):
        return [json_safe(item) for item in value]
    if isinstance(value, dict):
        return {str(k): json_safe(v) for k, v in value.items()}
    return str(value)


def _format_rows_for_model(columns: Sequence[str], rows: Sequence[Sequence[Any]]) -> str:
    sample = rows[:MAX_ROWS_SHOWN_TO_MODEL]
    payload = {
        "columns": list(columns),
        "row_count": len(rows),
        "truncated_for_model": len(rows) > MAX_ROWS_SHOWN_TO_MODEL,
        "rows": [[json_safe(cell) for cell in row] for row in sample],
    }
    return json.dumps(payload, separators=(",", ":"))


def answer_question(
    client: LLMClient,
    runner: SqlRunner,
    *,
    question: str,
    model: str,
    views_doc: str | None = None,
    max_steps: int = MAX_TOOL_CALLS,
) -> ChatResult:
    """Run the guarded text-to-SQL tool loop (at most `max_steps` SQL calls)."""
    started = time.monotonic()
    catalogue = views_doc if views_doc is not None else load_views_catalogue()
    system_prompt = load_chat_system_prompt(catalogue)
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": question.strip()},
    ]

    last_sql: str | None = None
    last_columns: tuple[str, ...] = ()
    last_rows: tuple[list[Any], ...] = ()
    last_model = model
    tool_calls_used = 0

    for _ in range(max_steps + 1):
        allow_tools = tool_calls_used < max_steps
        completion = client.complete(
            model=model,
            messages=messages,
            tools=[RUN_SQL_TOOL] if allow_tools else None,
            temperature=0.0,
            max_tokens=1800,
        )
        last_model = completion.model or model

        if not completion.tool_calls or not allow_tools:
            latency_ms = int((time.monotonic() - started) * 1000)
            return ChatResult(
                answer_md=completion.content or "I could not produce an answer for that question.",
                sql=last_sql,
                columns=last_columns,
                rows=last_rows,
                latency_ms=latency_ms,
                model=last_model,
            )

        # Record the assistant message containing tool_calls in OpenAI wire format.
        messages.append(
            {
                "role": "assistant",
                "content": completion.content or None,
                "tool_calls": [
                    {
                        "id": call.id,
                        "type": "function",
                        "function": {
                            "name": call.name,
                            "arguments": json.dumps(call.arguments),
                        },
                    }
                    for call in completion.tool_calls
                ],
            }
        )

        for call in completion.tool_calls:
            if tool_calls_used >= max_steps:
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call.id,
                        "content": json.dumps({"error": "Tool call limit reached (max 3)."}),
                    }
                )
                continue

            tool_calls_used += 1
            if call.name != "run_sql":
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call.id,
                        "content": json.dumps({"error": f"Unknown tool '{call.name}'"}),
                    }
                )
                continue

            raw_sql = str(call.arguments.get("sql") or "")
            try:
                validated = validate_sql(raw_sql)
                wrapped = wrap_limit(validated, max_rows=MAX_ROWS_RETURNED)
                result = runner.run_readonly(wrapped)
            except SqlGuardError as exc:
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call.id,
                        "content": json.dumps({"error": f"SQL rejected by guard: {exc}"}),
                    }
                )
                continue
            except Exception as exc:
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call.id,
                        "content": json.dumps({"error": f"SQL execution error: {exc}"}),
                    }
                )
                continue

            last_sql = validated
            last_columns = tuple(result.columns)
            last_rows = tuple(
                [json_safe(cell) for cell in row] for row in result.rows[:MAX_ROWS_RETURNED]
            )
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": call.id,
                    "content": _format_rows_for_model(last_columns, last_rows),
                }
            )

    latency_ms = int((time.monotonic() - started) * 1000)
    return ChatResult(
        answer_md=(
            "I reached the query limit before finishing the answer. Please rephrase the question."
        ),
        sql=last_sql,
        columns=last_columns,
        rows=last_rows,
        latency_ms=latency_ms,
        model=last_model,
        error="max_tool_calls_exceeded",
    )
