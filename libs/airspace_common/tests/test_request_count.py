import asyncio
import json
import urllib.request
from typing import Any

from airspace_common.request_count import CountRequests, RequestCounter, serve_count


def run(app: CountRequests, path: str) -> None:
    async def receive() -> dict[str, Any]:
        return {"type": "http.request"}

    async def send(message: dict[str, Any]) -> None:
        return None

    asyncio.run(app({"type": "http", "path": path}, receive, send))


def test_counts_requests_except_excluded_paths() -> None:
    seen: list[str] = []

    async def inner(scope: dict[str, Any], receive: Any, send: Any) -> None:
        seen.append(scope["path"])

    counter = RequestCounter()
    app = CountRequests(inner, counter, exclude={"/healthz"})
    for path in ("/a", "/healthz", "/b", "/a"):
        run(app, path)
    assert counter.total == 3
    assert seen == ["/a", "/healthz", "/b", "/a"]  # every request still reaches the app


def test_lifespan_events_are_not_counted() -> None:
    async def inner(scope: dict[str, Any], receive: Any, send: Any) -> None:
        return None

    counter = RequestCounter()
    app = CountRequests(inner, counter)
    asyncio.run(app({"type": "lifespan"}, None, None))
    assert counter.total == 0


def test_the_total_is_served_on_its_own_port() -> None:
    counter = RequestCounter()
    counter.add()
    counter.add()
    server = serve_count(counter, port=0)
    try:
        port = server.server_address[1]
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/requests", timeout=5) as r:
            body = json.load(r)
        assert body["requests"] == 2 and body["started_at"] == counter.started_at.isoformat()
    finally:
        server.shutdown()
