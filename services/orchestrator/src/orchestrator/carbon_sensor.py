"""Carbon-aware deferral of heavy jobs (MK.6, docs/adr/0006-carbon-aware-operations.md, part 2).

`backup`, `baseline_recompute` and `routes_refresh` have no schedules. Each keeps a nominal daily
tick and gets a deadline 12 h later; this sensor (every 5 min) launches the tick's run when

- the current intensity is *green* (< 200 gCO₂e/kWh), or
- it is no higher than every forecast hour left before the forced start, or
- only 2 h are left before the deadline (always, even when the signal is unreachable).

The run's window comes from the nominal tick, so a deferred run produces what an on-time run
would have. Its `carbon/nominal_at` tag lets the job record the nominal tick and its intensity
(`ops.job_runs.nominal_at`, `nominal_intensity_g_kwh`) next to what it actually emitted. A run
key per (job, tick) means each tick launches once. Ticks before the sensor's first evaluation
are left to the schedules that ran them.
"""

import json
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from typing import Any

from dagster import (
    DefaultSensorStatus,
    JobDefinition,
    RunRequest,
    SensorEvaluationContext,
    SensorResult,
    sensor,
)

from airspace_common.settings import JobsSettings
from orchestrator import baseline, routes
from orchestrator.backup import backup
from orchestrator.job_runs import NOMINAL_TAG

GREEN_BELOW = 200.0
FORCE_BEFORE_DEADLINE = timedelta(hours=2)
DEADLINE = timedelta(hours=12)
TIMEOUT_S = 10


@dataclass(frozen=True)
class Deferrable:
    job: JobDefinition
    daily_at: time
    run_config: Callable[[datetime], dict[str, Any]] | None = None
    deadline: timedelta = DEADLINE


def _window_config(op_name: str, window_for_tick: Callable[[datetime], tuple[datetime, datetime]]):
    def config(tick: datetime) -> dict[str, Any]:
        start, end = window_for_tick(tick)
        window = {"window_start": start.isoformat(), "window_end": end.isoformat()}
        return {"ops": {op_name: {"config": window}}}

    return config


DEFERRABLE = [
    Deferrable(backup, time(4, 0)),
    Deferrable(
        baseline.baseline_recompute,
        time(2, 0),
        _window_config("baseline_recompute_op", baseline.window_for_tick),
    ),
    Deferrable(
        routes.routes_refresh,
        time(8, 30),
        _window_config("routes_refresh_op", routes.window_for_tick),
    ),
]


def last_tick(now: datetime, daily_at: time) -> datetime:
    """The latest daily tick at or before `now`."""
    tick = datetime.combine(now.astimezone(UTC).date(), daily_at, UTC)
    return tick if tick <= now else tick - timedelta(days=1)


def should_launch(
    now: datetime,
    deadline: datetime,
    current: float | None,
    forecast: list[tuple[datetime, float]],
) -> tuple[bool, str]:
    """Whether to launch a deferred run now, and why (or what it waits for)."""
    force_at = deadline - FORCE_BEFORE_DEADLINE
    if now >= force_at:
        return True, "deadline"
    if current is None:
        return False, f"no signal; launching at {force_at:%H:%M} at the latest"
    if current < GREEN_BELOW:
        return True, "green"
    later = [(t, v) for t, v in forecast if t <= force_at]
    if not later or current <= min(v for _, v in later):
        return True, "greenest_hour"
    best_t, best_v = min(later, key=lambda p: (p[1], p[0]))
    return False, f"waiting for {best_t:%H:%M} ({best_v:.0f} g/kWh, now {current:.0f})"


def _get(url: str) -> Any:
    with urllib.request.urlopen(url, timeout=TIMEOUT_S) as r:
        return json.load(r)


def fetch_signal(base_url: str, until: datetime, now: datetime) -> tuple[float, list]:
    """The current intensity and the hourly forecast up to `until` from carbon-signal."""
    current = float(_get(f"{base_url}/v1/intensity")["intensity_g_kwh"])
    hours = min(max(int((until - now).total_seconds() // 3600) + 1, 1), 48)
    body = _get(f"{base_url}/v1/forecast?{urllib.parse.urlencode({'hours': hours})}")
    points = [
        (datetime.fromisoformat(p["at"].replace("Z", "+00:00")), float(p["intensity_g_kwh"]))
        for p in body["points"]
    ]
    return current, points


@sensor(
    jobs=[d.job for d in DEFERRABLE],
    minimum_interval_seconds=300,
    default_status=DefaultSensorStatus.RUNNING,
    description="Launches backup, baseline_recompute and routes_refresh in the greenest hour "
    "before their 12 h deadline (ADR-0006).",
)
def carbon_deferral_sensor(context: SensorEvaluationContext) -> SensorResult:
    now = datetime.now(UTC)
    since = datetime.fromisoformat(context.cursor) if context.cursor else now
    pending = []
    for d in DEFERRABLE:
        nominal = last_tick(now, d.daily_at)
        if nominal >= since:
            pending.append((d, nominal, nominal + d.deadline))
    if not pending:
        return SensorResult(skip_reason="no tick pending", cursor=since.isoformat())

    current: float | None = None
    forecast: list[tuple[datetime, float]] = []
    try:
        current, forecast = fetch_signal(
            JobsSettings().carbon_signal_url, max(dl for _, _, dl in pending), now
        )
    except Exception as exc:  # fail safe: launch at the deadline
        context.log.warning(f"carbon-signal unavailable ({exc}); runs start at their deadline")

    requests, waiting = [], []
    for d, nominal, deadline in pending:
        launch, reason = should_launch(now, deadline, current, forecast)
        if launch:
            requests.append(
                RunRequest(
                    run_key=f"{d.job.name}:{nominal.isoformat()}",
                    job_name=d.job.name,
                    run_config=d.run_config(nominal) if d.run_config else {},
                    tags={NOMINAL_TAG: nominal.isoformat(), "carbon/reason": reason},
                )
            )
        else:
            waiting.append(f"{d.job.name} ({nominal:%m-%d %H:%M}): {reason}")
    return SensorResult(
        run_requests=requests,
        skip_reason=None if requests else "; ".join(waiting),
        cursor=since.isoformat(),
    )
