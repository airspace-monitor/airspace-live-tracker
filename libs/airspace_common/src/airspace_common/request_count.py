"""Request counting for the per-request gCO₂e estimate (MK.5, ADR-0006).

public-api and ingest-api count the requests they serve (health checks excluded) with an ASGI
middleware and expose the running total on a separate port, `GET http://<pod IP>:9100/requests`
→ `{"requests": n, "started_at": "..."}`. The port is in no Service, so only workloads inside the
cluster reach it; the carbon-controller reads every pod's total each 5 minutes and stores the
difference next to the service's energy (`ops.service_energy.requests`).
"""

import json
import threading
from collections.abc import Awaitable, Callable, Iterable
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

COUNT_PORT = 9100


class RequestCounter:
    """A thread-safe running total of served requests since this process started."""

    def __init__(self) -> None:
        self.started_at = datetime.now(UTC)
        self._n = 0
        self._lock = threading.Lock()

    def add(self) -> None:
        with self._lock:
            self._n += 1

    @property
    def total(self) -> int:
        with self._lock:
            return self._n

    def snapshot(self) -> dict[str, Any]:
        return {"requests": self.total, "started_at": self.started_at.isoformat()}


Scope = dict[str, Any]
App = Callable[
    [Scope, Callable[..., Awaitable[Any]], Callable[..., Awaitable[Any]]], Awaitable[None]
]


class CountRequests:
    """ASGI middleware: counts every HTTP request except those to `exclude` paths."""

    def __init__(self, app: App, counter: RequestCounter, exclude: Iterable[str] = ()) -> None:
        self.app = app
        self.counter = counter
        self.exclude = frozenset(exclude)

    async def __call__(self, scope: Scope, receive: Any, send: Any) -> None:
        if scope["type"] == "http" and scope.get("path") not in self.exclude:
            self.counter.add()
        await self.app(scope, receive, send)


def serve_count(counter: RequestCounter, port: int = COUNT_PORT) -> ThreadingHTTPServer:
    """Serves `GET /requests` on `port` from a daemon thread; returns the server."""

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            if self.path != "/requests":
                self.send_error(404)
                return
            body = json.dumps(counter.snapshot()).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

    server = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    threading.Thread(target=server.serve_forever, name="request-count", daemon=True).start()
    return server
