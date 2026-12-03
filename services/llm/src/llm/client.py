"""Provider-agnostic OpenAI-compatible chat completions client (docs/07-llm.md).

Defaults to Groq's free tier (`https://api.groq.com/openai/v1`, `openai/gpt-oss-120b`),
and works unchanged with any OpenAI-compatible endpoint (Groq, Google Gemini OpenAI compat,
OpenRouter, Ollama, OpenAI) via `LLM_BASE_URL`, `LLM_API_KEY`, and `LLM_MODEL_*`.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx


@dataclass(frozen=True, slots=True)
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass(frozen=True, slots=True)
class Completion:
    content: str
    tool_calls: tuple[ToolCall, ...] = field(default_factory=tuple)
    model: str = ""
    input_tokens: int | None = None
    output_tokens: int | None = None


class LLMClient(Protocol):
    def complete(
        self,
        *,
        model: str,
        messages: Sequence[dict[str, Any]],
        tools: Sequence[dict[str, Any]] | None = None,
        temperature: float = 0.0,
        max_tokens: int = 800,
    ) -> Completion: ...


class LLMError(RuntimeError):
    """Raised when the upstream LLM provider returns an HTTP or payload error."""

    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class OpenAICompatClient:
    """Thin synchronous client for `/chat/completions` on any OpenAI-compatible API."""

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        timeout_seconds: float = 30.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.timeout_seconds = timeout_seconds
        self._transport = transport

    def complete(
        self,
        *,
        model: str,
        messages: Sequence[dict[str, Any]],
        tools: Sequence[dict[str, Any]] | None = None,
        temperature: float = 0.0,
        max_tokens: int = 800,
    ) -> Completion:
        payload: dict[str, Any] = {
            "model": model,
            "messages": list(messages),
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if tools:
            payload["tools"] = list(tools)
            payload["tool_choice"] = "auto"

        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        try:
            with httpx.Client(timeout=self.timeout_seconds, transport=self._transport) as client:
                response = client.post(
                    f"{self.base_url}/chat/completions",
                    headers=headers,
                    json=payload,
                )
        except httpx.HTTPError as exc:
            raise LLMError(f"LLM request failed: {exc}") from exc

        if response.status_code >= 400:
            body = response.text[:300]
            raise LLMError(
                f"LLM provider returned HTTP {response.status_code}: {body}",
                status_code=response.status_code,
            )

        try:
            data = response.json()
            choice = data["choices"][0]["message"]
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise LLMError(f"Malformed LLM response: {exc}") from exc

        raw_calls = choice.get("tool_calls") or []
        parsed_calls: list[ToolCall] = []
        for item in raw_calls:
            fn = item.get("function") or {}
            raw_args = fn.get("arguments", "{}")
            if isinstance(raw_args, str):
                try:
                    args = json.loads(raw_args) if raw_args.strip() else {}
                except json.JSONDecodeError:
                    args = {"raw": raw_args}
            elif isinstance(raw_args, dict):
                args = raw_args
            else:
                args = {}
            parsed_calls.append(
                ToolCall(
                    id=str(item.get("id", "")),
                    name=str(fn.get("name", "")),
                    arguments=args,
                )
            )

        usage = data.get("usage") or {}
        in_tok = usage.get("prompt_tokens")
        out_tok = usage.get("completion_tokens")
        return Completion(
            content=str(choice.get("content") or "").strip(),
            tool_calls=tuple(parsed_calls),
            model=str(data.get("model") or model),
            input_tokens=int(in_tok) if isinstance(in_tok, int) else None,
            output_tokens=int(out_tok) if isinstance(out_tok, int) else None,
        )
