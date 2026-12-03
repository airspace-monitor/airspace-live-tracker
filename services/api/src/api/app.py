"""public-api read endpoints (`docs/05-api-contract.md`)."""

import asyncio
import contextlib
import json
import threading
import time
from collections import deque
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

import structlog
from fastapi import APIRouter, FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse

from airspace_common.log import configure_logging
from airspace_common.request_count import CountRequests, RequestCounter, serve_count
from airspace_common.settings import ApiSettings
from airspace_common.timefmt import iso_z
from api.models import (
    FIELDS,
    AircraftDetail,
    AirportInfo,
    AnomalyBucket,
    Arrivals,
    BriefingRow,
    EventRow,
    Snapshot,
    StateRow,
)
from api.notifier import EVENT_CHANNEL, SNAPSHOT_CHANNEL, Notifier, Notify, PgNotifier
from api.store import Bbox, PgLlmRunner, PgStore, Store
from llm.briefing import next_briefing_time
from llm.chat import SqlRunner, answer_question
from llm.client import LLMClient, LLMError, OpenAICompatClient

CADENCE_SECONDS = 90
DEGRADED_AFTER_SECONDS = 300
MAX_TRACK_MINUTES = 240
DEFAULT_EVENT_LIMIT = 50
MAX_EVENT_LIMIT = 100
SSE_KEEPALIVE_SECONDS = 20
API_PREFIX = "/api/v1"
DEFAULT_RATE_LIMIT_REQUESTS = 60
DEFAULT_RATE_LIMIT_WINDOW_SECONDS = 10.0
DEFAULT_CORS_ORIGIN_REGEX = r"https://([a-z0-9-]+\.)?airspace-live-tracker\.pages\.dev"
TARGET_AIRPORTS = {"LOWW", "LZIB", "LHBP"}
MAX_CHAT_QUESTION_LENGTH = 500
CHAT_IP_WINDOW_SECONDS = 3600.0
DEFAULT_CHAT_PER_IP_PER_HOUR = 10
DEFAULT_CHAT_DAILY_CAP = 200
DEFAULT_CHAT_MODEL = "openai/gpt-oss-120b"

log = structlog.get_logger()


class RollingWindowRateLimiter:
    """In-memory rolling-window limiter for `POST /chat` (10/hour per IP, never stored)."""

    def __init__(self, max_requests: int, window_seconds: float) -> None:
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def hit(self, key: str, now: float | None = None) -> tuple[bool, float]:
        current = time.monotonic() if now is None else now
        cutoff = current - self.window_seconds
        with self._lock:
            timestamps = self._hits.setdefault(key, deque())
            while timestamps and timestamps[0] <= cutoff:
                timestamps.popleft()
            if len(timestamps) >= self.max_requests:
                retry_after = max(1.0, self.window_seconds - (current - timestamps[0]))
                return False, retry_after
            timestamps.append(current)
            if len(self._hits) > 10_000:
                stale = [k for k, q in self._hits.items() if not q or q[-1] <= cutoff]
                for k in stale:
                    self._hits.pop(k, None)
            return True, 0.0


class FixedWindowRateLimiter:
    """A small in-memory limiter keyed by client IP; one process, reset on restart."""

    def __init__(self, max_requests: int, window_seconds: float) -> None:
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._buckets: dict[str, tuple[float, int]] = {}
        self._lock = threading.Lock()

    def hit(self, key: str, now: float | None = None) -> tuple[bool, float]:
        """Return (allowed, retry_after_seconds)."""
        current = time.monotonic() if now is None else now
        with self._lock:
            started, count = self._buckets.get(key, (current, 0))
            if current - started >= self.window_seconds:
                started, count = current, 0
            count += 1
            self._buckets[key] = (started, count)
            if len(self._buckets) > 10_000:
                self._prune(current)
            if count > self.max_requests:
                return False, max(1.0, self.window_seconds - (current - started))
            return True, 0.0

    def _prune(self, now: float) -> None:
        stale = [
            key
            for key, (started, _) in self._buckets.items()
            if now - started >= self.window_seconds
        ]
        for key in stale:
            self._buckets.pop(key, None)


class BadRequest(Exception):
    """A client-side parameter error, answered with 422 and an error envelope."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _error(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": message}}, status_code=status)


def parse_bbox(raw: str) -> Bbox:
    parts = raw.split(",")
    if len(parts) != 4:
        raise BadRequest("invalid_bbox", "bbox must be minLon,minLat,maxLon,maxLat")
    try:
        min_lon, min_lat, max_lon, max_lat = (float(part) for part in parts)
    except ValueError as exc:
        raise BadRequest("invalid_bbox", "bbox values must be numbers") from exc
    if not (-180 <= min_lon <= max_lon <= 180) or not (-90 <= min_lat <= max_lat <= 90):
        raise BadRequest("invalid_bbox", "bbox is outside the world, or min is greater than max")
    return min_lon, min_lat, max_lon, max_lat


def parse_snapshot_time(raw: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError as exc:
        raise BadRequest("invalid_timestamp", "t must be an ISO-8601 timestamp") from exc
    if parsed.tzinfo is None:
        raise BadRequest("invalid_timestamp", "t must carry a timezone, for example the Z suffix")
    return parsed.astimezone(UTC)


def parse_minutes(raw: str | None) -> int:
    if raw is None:
        return 60
    try:
        minutes = int(raw)
    except ValueError as exc:
        raise BadRequest("invalid_minutes", "minutes must be a whole number") from exc
    if not 1 <= minutes <= MAX_TRACK_MINUTES:
        raise BadRequest("invalid_minutes", f"minutes must be between 1 and {MAX_TRACK_MINUTES}")
    return minutes


def parse_limit(raw: str | None) -> int:
    if raw is None:
        return DEFAULT_EVENT_LIMIT
    try:
        limit = int(raw)
    except ValueError as exc:
        raise BadRequest("invalid_limit", "limit must be a whole number") from exc
    if not 1 <= limit <= MAX_EVENT_LIMIT:
        raise BadRequest("invalid_limit", f"limit must be between 1 and {MAX_EVENT_LIMIT}")
    return limit


def parse_cursor(before_ts: str | None, before_id: str | None) -> tuple[datetime, int] | None:
    """The `(ts, event_id)` pair of the previous page, or None for the first page."""
    if before_ts is None and before_id is None:
        return None
    if before_ts is None or before_id is None:
        raise BadRequest("invalid_cursor", "before_ts and before_id must be passed together")
    try:
        event_id = int(before_id)
    except ValueError as exc:
        raise BadRequest("invalid_cursor", "before_id must be a whole number") from exc
    try:
        return parse_snapshot_time(before_ts), event_id
    except BadRequest as exc:
        raise BadRequest("invalid_cursor", str(exc)) from exc


def _last_state(state: StateRow, at: datetime) -> dict[str, Any]:
    return {
        "time": iso_z(at, "seconds"),
        "lon": state.lon,
        "lat": state.lat,
        "alt_m": state.alt_m,
        "vel_ms": state.vel_ms,
        "track_deg": state.track_deg,
        "vrate_ms": state.vrate_ms,
        "pos_age_s": state.pos_age_s,
    }


def snapshot_payload(snapshot: Snapshot) -> dict[str, Any]:
    return {
        "snapshot_time": iso_z(snapshot.snapshot_time, "seconds"),
        "next_expected_at": iso_z(
            snapshot.snapshot_time + timedelta(seconds=CADENCE_SECONDS), "seconds"
        ),
        "fields": list(FIELDS),
        "states": [state.as_list() for state in snapshot.states],
    }


def event_payload(event: EventRow) -> dict[str, Any]:
    """The shape of one event in `/events` and in the SSE `event` frame."""
    return {
        "event_id": event.event_id,
        "ts": iso_z(event.ts, "seconds"),
        "kind": event.kind,
        "severity": event.severity,
        "title": event.title,
        "icao24": event.icao24,
        "airport_icao": event.airport_icao,
        "lon": event.lon,
        "lat": event.lat,
    }


def _sse(event: str, data: dict[str, Any]) -> str:
    """One SSE frame: an event name, one data line, and a blank line to terminate it."""
    return f"event: {event}\ndata: {json.dumps(data, separators=(',', ':'))}\n\n"


async def sse_frames(store: Store, notifier: Notifier) -> AsyncIterator[str]:
    """Turn database notifications into SSE frames, with a keep-alive every 20 s.

    The listener runs in a worker thread and posts each notification into an asyncio queue,
    so the frame loop can wait on that queue with a timeout: the timeout is what produces the
    keep-alive. Waiting directly on a blocking source would freeze the event loop instead.
    """
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue[Notify | None] = asyncio.Queue(maxsize=256)
    stop = threading.Event()

    def post(item: Notify | None) -> None:
        with contextlib.suppress(asyncio.QueueFull):
            queue.put_nowait(item)

    def pump() -> None:
        try:
            for note in notifier.listen(stop):
                loop.call_soon_threadsafe(post, note)
        except Exception:
            log.exception("stream_source_failed")
        finally:
            # `None` tells the frame loop that the source has ended.
            with contextlib.suppress(RuntimeError):
                loop.call_soon_threadsafe(post, None)

    thread = threading.Thread(target=pump, name="sse-listener", daemon=True)
    thread.start()
    try:
        while True:
            try:
                note = await asyncio.wait_for(queue.get(), timeout=SSE_KEEPALIVE_SECONDS)
            except TimeoutError:
                yield ": keep-alive\n\n"
                continue
            if note is None:
                return
            frame = await _frame_for(store, note)
            if frame is not None:
                yield frame
    finally:
        stop.set()


async def _frame_for(store: Store, note: Notify) -> str | None:
    """Map one notification to one frame; unknown channels and dangling ids are dropped."""
    if note.channel == SNAPSHOT_CHANNEL:
        payload = note.payload.strip()
        return None if not payload else _sse("snapshot_ready", {"snapshot_time": payload})
    if note.channel == EVENT_CHANNEL:
        try:
            event_id = int(note.payload)
        except ValueError:
            log.warning("stream_bad_event_payload", payload=note.payload)
            return None
        row = await run_in_threadpool(store.event, event_id)
        return None if row is None else _sse("event", event_payload(row))
    return None


def _airport_payload(info: AirportInfo) -> dict[str, Any]:
    return {"name": info.name, "iata": info.iata, "country": info.country}


def aircraft_payload(detail: AircraftDetail) -> dict[str, Any]:
    flight = None
    if detail.flight_id is not None:
        flight = {
            "flight_id": detail.flight_id,
            "first_seen": None
            if detail.flight_first_seen is None
            else iso_z(detail.flight_first_seen, "seconds"),
            "dep_icao": detail.dep_icao,
            "dep_source": detail.dep_source,
        }
    destination = None
    if detail.destination is not None:
        destination = {
            "predicted_at": iso_z(detail.destination.predicted_at, "seconds"),
            "method": detail.destination.method,
            "candidates": [
                {"icao": candidate.icao, "p": candidate.p}
                for candidate in detail.destination.candidates
            ],
        }
    eta = None
    if detail.eta is not None:
        eta = {
            "airport_icao": detail.eta.airport_icao,
            "p10": iso_z(detail.eta.p10, "seconds"),
            "p50": iso_z(detail.eta.p50, "seconds"),
            "p90": iso_z(detail.eta.p90, "seconds"),
            "model_version": detail.eta.model_version,
        }
    payload: dict[str, Any] = {
        "icao24": detail.state.icao24,
        "callsign": detail.state.callsign,
        "registration": detail.registration,
        "typecode": detail.typecode,
        "operator": detail.operator,
        "airline": detail.airline,
        "last_state": _last_state(detail.state, detail.snapshot_time),
        "flight": flight,
        "destination": destination,
        "eta": eta,
    }
    if detail.airports:
        payload["airports"] = {
            icao: _airport_payload(info) for icao, info in detail.airports.items()
        }
    return payload


def arrivals_payload(arrivals: Arrivals) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "airport_icao": arrivals.airport_icao,
        "generated_at": iso_z(arrivals.generated_at, "seconds"),
        "flights": [
            {
                "icao24": flight.icao24,
                "callsign": flight.callsign,
                "dep_icao": flight.dep_icao,
                "eta_p50": iso_z(flight.eta_p50, "seconds"),
                "eta_p10": None if flight.eta_p10 is None else iso_z(flight.eta_p10, "seconds"),
                "eta_p90": None if flight.eta_p90 is None else iso_z(flight.eta_p90, "seconds"),
                "distance_km": flight.distance_km,
                "phase": flight.phase,
            }
            for flight in arrivals.flights
        ],
    }
    if arrivals.airports:
        payload["airports"] = {
            icao: _airport_payload(info) for icao, info in arrivals.airports.items()
        }
    return payload


def anomalies_payload(anomalies: AnomalyBucket) -> dict[str, Any]:
    return {
        "bucket": iso_z(anomalies.bucket, "seconds"),
        "baseline_kind": anomalies.baseline_kind,
        "cells": [
            {
                "h3": cell.h3,
                "observed": cell.observed,
                "expected": cell.expected,
                "z": cell.z,
                "direction": cell.direction,
                "persistent": cell.persistent,
            }
            for cell in anomalies.cells
        ],
    }


def briefing_payload(briefing: BriefingRow) -> dict[str, Any]:
    return {
        "generated_at": iso_z(briefing.generated_at, "seconds"),
        "window_end": iso_z(briefing.window_end, "seconds"),
        "model": briefing.model,
        "content_md": briefing.content_md,
        "next_at": next_briefing_time(briefing.window_end),
    }


def build_app(
    store: Store,
    notifier: Notifier,
    *,
    cors_origins: list[str] | None = None,
    cors_origin_regex: str | None = None,
    rate_limit_requests: int = DEFAULT_RATE_LIMIT_REQUESTS,
    rate_limit_window_seconds: float = DEFAULT_RATE_LIMIT_WINDOW_SECONDS,
    chat_client: LLMClient | None = None,
    sql_runner: SqlRunner | None = None,
    chat_model: str = DEFAULT_CHAT_MODEL,
    chat_per_ip_per_hour: int = DEFAULT_CHAT_PER_IP_PER_HOUR,
    chat_daily_cap: int = DEFAULT_CHAT_DAILY_CAP,
    views_doc: str | None = None,
) -> FastAPI:
    app = FastAPI(
        title="airspace public-api",
        docs_url=None,
        redoc_url=None,
        openapi_url=f"{API_PREFIX}/openapi.json",
    )
    router = APIRouter(prefix=API_PREFIX)
    limiter = FixedWindowRateLimiter(rate_limit_requests, rate_limit_window_seconds)
    chat_limiter = RollingWindowRateLimiter(chat_per_ip_per_hour, CHAT_IP_WINDOW_SECONDS)

    @app.middleware("http")
    async def rate_limit_middleware(request: Request, call_next: Any) -> Any:
        if request.method == "OPTIONS" or request.url.path == f"{API_PREFIX}/health":
            return await call_next(request)
        client_ip = request.headers.get("CF-Connecting-IP") or (
            request.client.host if request.client else "unknown"
        )
        allowed, retry_after = limiter.hit(client_ip)
        if not allowed:
            response = _error(429, "rate_limited", "too many requests")
            response.headers["Retry-After"] = str(max(1, int(retry_after)))
            return response
        return await call_next(request)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins or ["http://localhost:5173", "http://127.0.0.1:5173"],
        allow_origin_regex=cors_origin_regex or DEFAULT_CORS_ORIGIN_REGEX,
        allow_credentials=False,
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type"],
        max_age=600,
    )

    @router.get("/live/snapshot")
    async def live_snapshot(bbox: str | None = None, t: str | None = None) -> JSONResponse:
        try:
            box = parse_bbox(bbox) if bbox else None
            at = parse_snapshot_time(t) if t else None
        except BadRequest as exc:
            return _error(422, exc.code, exc.message)
        try:
            snapshot = await run_in_threadpool(store.snapshot, at, box)
        except Exception:
            log.exception("snapshot_query_failed")
            return _error(503, "database_unavailable", "the database is not reachable")
        if snapshot is None:
            if at is not None:
                return _error(404, "snapshot_not_found", "no state vectors at that snapshot_time")
            return _error(503, "no_live_data", "no snapshot in the last 10 minutes")
        headers = (
            {"Cache-Control": "public, max-age=86400, immutable"}
            if at is not None
            else {"Cache-Control": "no-store"}
        )
        return JSONResponse(snapshot_payload(snapshot), headers=headers)

    @router.get("/aircraft/{icao24}")
    async def aircraft(icao24: str) -> JSONResponse:
        try:
            detail = await run_in_threadpool(store.aircraft, icao24.strip().lower())
        except Exception:
            log.exception("aircraft_query_failed", icao24=icao24)
            return _error(503, "database_unavailable", "the database is not reachable")
        if detail is None:
            return _error(
                404, "aircraft_not_found", "no state vectors for that icao24 in the last 30 minutes"
            )
        return JSONResponse(aircraft_payload(detail))

    @router.get("/aircraft/{icao24}/track")
    async def aircraft_track(icao24: str, minutes: str | None = None) -> JSONResponse:
        try:
            window = parse_minutes(minutes)
        except BadRequest as exc:
            return _error(422, exc.code, exc.message)
        key = icao24.strip().lower()
        try:
            points = await run_in_threadpool(store.track, key, window)
        except Exception:
            log.exception("track_query_failed", icao24=key)
            return _error(503, "database_unavailable", "the database is not reachable")
        return JSONResponse(
            {"icao24": key, "points": [point.as_list() for point in points]},
            headers={"Cache-Control": "no-store"},
        )

    @router.get("/live/stream")
    async def live_stream() -> StreamingResponse:
        # `X-Accel-Buffering: no` stops nginx-style proxies buffering the stream into silence.
        return StreamingResponse(
            sse_frames(store, notifier),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-store",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    @router.get("/events")
    async def events(
        limit: str | None = None, before_ts: str | None = None, before_id: str | None = None
    ) -> JSONResponse:
        try:
            size = parse_limit(limit)
            cursor = parse_cursor(before_ts, before_id)
        except BadRequest as exc:
            return _error(422, exc.code, exc.message)
        try:
            rows = await run_in_threadpool(store.events, size, cursor)
        except Exception:
            log.exception("events_query_failed")
            return _error(503, "database_unavailable", "the database is not reachable")
        next_cursor = None
        if len(rows) == size:
            last = rows[-1]
            next_cursor = {"before_ts": iso_z(last.ts, "seconds"), "before_id": last.event_id}
        return JSONResponse(
            {"events": [event_payload(row) for row in rows], "next_cursor": next_cursor},
            headers={"Cache-Control": "no-store"},
        )

    @router.get("/stats")
    async def stats() -> JSONResponse:
        try:
            numbers = await run_in_threadpool(store.stats)
        except Exception:
            log.exception("stats_query_failed")
            return _error(503, "database_unavailable", "the database is not reachable")
        return JSONResponse(
            {
                "aircraft_now": numbers.aircraft_now,
                "snapshot_time": None
                if numbers.snapshot_time is None
                else iso_z(numbers.snapshot_time, "seconds"),
                "collectors_online": numbers.collectors_online,
                "rows_today": numbers.rows_today,
                "dq_status": numbers.dq_status,
            },
            headers={"Cache-Control": "no-store"},
        )

    @router.get("/arrivals")
    async def arrivals(airport: str = "LOWW") -> JSONResponse:
        code = airport.strip().upper()
        if code not in TARGET_AIRPORTS:
            return _error(422, "invalid_airport", "airport must be one of LOWW, LZIB or LHBP")
        try:
            rows = await run_in_threadpool(store.arrivals, code)
        except Exception:
            log.exception("arrivals_query_failed", airport=code)
            return _error(503, "database_unavailable", "the database is not reachable")
        return JSONResponse(arrivals_payload(rows), headers={"Cache-Control": "no-store"})

    @router.get("/anomalies")
    async def anomalies(bucket: str | None = None) -> JSONResponse:
        try:
            at = None if bucket in (None, "latest") else parse_snapshot_time(bucket)
        except BadRequest as exc:
            return _error(422, exc.code, exc.message)
        try:
            rows = await run_in_threadpool(store.anomalies, at)
        except Exception:
            log.exception("anomalies_query_failed")
            return _error(503, "database_unavailable", "the database is not reachable")
        if rows is None:
            return _error(404, "anomalies_not_found", "no scored anomaly bucket yet")
        return JSONResponse(anomalies_payload(rows), headers={"Cache-Control": "no-store"})

    @router.get("/briefing/latest")
    async def briefing_latest() -> JSONResponse:
        try:
            briefing = await run_in_threadpool(store.latest_briefing)
        except Exception:
            log.exception("briefing_query_failed")
            return _error(503, "database_unavailable", "the database is not reachable")
        if briefing is None:
            return _error(404, "briefing_not_found", "no passing briefing available yet")
        return JSONResponse(briefing_payload(briefing), headers={"Cache-Control": "no-store"})

    @router.post("/chat")
    async def chat(request: Request) -> JSONResponse:
        try:
            body = await request.json()
        except Exception:
            return _error(422, "invalid_body", "request body must be valid JSON")
        if not isinstance(body, dict) or not isinstance(body.get("question"), str):
            return _error(422, "invalid_question", "question must be a non-empty string")
        question = body["question"].strip()
        if not question:
            return _error(422, "invalid_question", "question must not be empty")
        if len(question) > MAX_CHAT_QUESTION_LENGTH:
            return _error(
                422,
                "question_too_long",
                f"question must be at most {MAX_CHAT_QUESTION_LENGTH} characters",
            )
        if chat_client is None or sql_runner is None:
            return _error(
                503,
                "chat_unavailable",
                "AI chat is not configured on this server (missing LLM_API_KEY)",
            )

        client_ip = request.headers.get("CF-Connecting-IP") or (
            request.client.host if request.client else "unknown"
        )
        allowed, retry_after = chat_limiter.hit(client_ip)
        if not allowed:
            response = _error(429, "rate_limited", "limit reached, try again later")
            response.headers["Retry-After"] = str(max(1, int(retry_after)))
            return response

        try:
            today_count = await run_in_threadpool(store.chat_count_today)
        except Exception:
            log.exception("chat_cap_query_failed")
            return _error(503, "database_unavailable", "the database is not reachable")
        if today_count >= chat_daily_cap:
            return _error(
                429, "daily_cap_reached", "daily question cap reached, try again tomorrow"
            )

        asked_at = datetime.now(UTC)
        started = time.monotonic()
        try:
            result = await run_in_threadpool(
                answer_question,
                chat_client,
                sql_runner,
                question=question,
                model=chat_model,
                views_doc=views_doc,
            )
        except LLMError as exc:
            latency_ms = int((time.monotonic() - started) * 1000)
            log.warning("chat_llm_error", error=str(exc))
            with contextlib.suppress(Exception):
                await run_in_threadpool(
                    store.log_chat,
                    asked_at=asked_at,
                    question=question,
                    sql=None,
                    row_count=None,
                    answer_md=None,
                    latency_ms=latency_ms,
                    error=str(exc)[:500],
                    model=chat_model,
                )
            if exc.status_code == 429:
                return _error(429, "upstream_rate_limited", "busy, try again in a minute")
            return _error(502, "llm_error", "upstream AI provider failed, try again later")
        except Exception:
            log.exception("chat_failed")
            return _error(500, "chat_error", "failed to answer question")

        with contextlib.suppress(Exception):
            await run_in_threadpool(
                store.log_chat,
                asked_at=asked_at,
                question=question,
                sql=result.sql,
                row_count=len(result.rows) if result.sql is not None else None,
                answer_md=result.answer_md,
                latency_ms=result.latency_ms,
                error=result.error,
                model=result.model,
            )

        return JSONResponse(
            {
                "answer_md": result.answer_md,
                "sql": result.sql,
                "columns": list(result.columns),
                "rows": list(result.rows),
                "latency_ms": result.latency_ms,
            },
            headers={"Cache-Control": "no-store"},
        )

    @router.get("/health")
    async def health() -> JSONResponse:
        try:
            last = await run_in_threadpool(store.last_snapshot_time)
        except Exception:
            log.exception("health_query_failed")
            return JSONResponse(
                {"status": "degraded", "db": "error", "last_snapshot_age_s": None}, status_code=503
            )
        age = None if last is None else int((datetime.now(UTC) - last).total_seconds())
        status = "ok" if age is not None and age <= DEGRADED_AFTER_SECONDS else "degraded"
        return JSONResponse({"status": status, "db": "ok", "last_snapshot_age_s": age})

    app.include_router(router)
    return app


def create_app() -> FastAPI:
    """Entry point for uvicorn."""
    settings = ApiSettings()
    configure_logging("api")
    dsn = settings.database_url.get_secret_value()
    store = PgStore(dsn)
    notifier = PgNotifier(dsn)

    llm_api_key = settings.llm_api_key.get_secret_value().strip() if settings.llm_api_key else ""
    llm_dsn = (
        settings.llm_readonly_database_url.get_secret_value().strip()
        if settings.llm_readonly_database_url
        else ""
    )
    chat_client = (
        OpenAICompatClient(
            base_url=settings.llm_base_url,
            api_key=llm_api_key,
            timeout_seconds=settings.llm_timeout_seconds,
        )
        if llm_api_key
        else None
    )
    sql_runner = PgLlmRunner(llm_dsn) if llm_dsn and chat_client is not None else None

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        store.open()
        if sql_runner is not None:
            sql_runner.open()
        try:
            yield
        finally:
            if sql_runner is not None:
                sql_runner.close()
            store.close()

    app = build_app(
        store,
        notifier,
        cors_origins=settings.cors_origin_list,
        cors_origin_regex=settings.cors_allowed_origin_regex,
        rate_limit_requests=settings.rate_limit_requests,
        rate_limit_window_seconds=settings.rate_limit_window_seconds,
        chat_client=chat_client,
        sql_runner=sql_runner,
        chat_model=settings.llm_model_chat,
        chat_per_ip_per_hour=settings.chat_per_ip_per_hour,
        chat_daily_cap=settings.chat_daily_cap,
    )
    app.router.lifespan_context = lifespan
    # Served requests for the per-request gCO2e (MK.5); health checks are not counted.
    counter = RequestCounter()
    app.add_middleware(CountRequests, counter=counter, exclude={f"{API_PREFIX}/health"})
    serve_count(counter)
    return app
