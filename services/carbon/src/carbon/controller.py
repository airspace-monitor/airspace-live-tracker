"""carbon-controller (MK.6, docs/adr/0006-carbon-aware-operations.md, part 2 and 3).

One loop, every 30 s:

- **SLO probes:** ingest-api `/healthz`, public-api `/api/v1/health` (snapshot age) and
  `/api/v1/live/snapshot` (latency) into `ops.slo_probes`.
- **Mode (every minute):** the signal's class (green < 200, dirty > 350 gCO₂e/kWh) must hold for
  10 min before the mode changes. *eco* while dirty, *normal* otherwise. A change is written to
  `ops.carbon_mode` and applied to the public-api HPA (max 1 replica in eco, 3 otherwise). The
  Dagster schedules read the mode (`dq_checks` runs every 3 h in eco).
- **Guardrail:** in eco, if the live-map p95 latency over 15 min passes 500 ms, the cap is lifted
  at once (`reason = slo_guardrail`); the mode stays eco until the signal changes it.
- **Service energy (every 5 min):** each service's pod CPU from metrics-server × W per core into
  `ops.service_energy`, with the current intensity and gCO₂e.

The controller is the only workload with Kubernetes write access: one Role allows `get`/`patch`
on the HPA named public-api and reading pod metrics. Outside a cluster (local runs) the
Kubernetes parts are skipped. Every step fails safe: an error is logged and the loop goes on;
without a signal the mode stays as it is.
"""

import logging
import math
import time as _time
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import psycopg

from airspace_common.request_count import COUNT_PORT
from airspace_common.settings import ControllerSettings

log = logging.getLogger("carbon.controller")

GREEN_BELOW = 200.0
DIRTY_ABOVE = 350.0
HOLD = timedelta(minutes=10)
PROBE_EVERY_S = 30
FRESH_MAX_AGE_S = 180
FAST_MAX_MS = 500.0
GUARDRAIL_WINDOW = timedelta(minutes=15)
ENERGY_EVERY = timedelta(minutes=5)
HEARTBEAT = Path("/tmp/alive")
COUNTING_SERVICES = {"public-api", "ingest-api"}  # serve requests and count them (MK.5)
SA_DIR = Path("/var/run/secrets/kubernetes.io/serviceaccount")


def classify(intensity: float) -> str:
    if intensity < GREEN_BELOW:
        return "green"
    if intensity > DIRTY_ABOVE:
        return "dirty"
    return "normal"


class ModeMachine:
    """eco once the signal has been dirty for 10 min; normal once it has been not dirty for
    10 min. Readings in between that flip back reset the clock (no flapping)."""

    def __init__(self, mode: str = "normal") -> None:
        self.mode = mode
        self.pending_since: datetime | None = None

    def feed(self, at: datetime, intensity: float) -> str | None:
        """Returns the new mode when it changes."""
        wants = "eco" if classify(intensity) == "dirty" else "normal"
        if wants == self.mode:
            self.pending_since = None
            return None
        if self.pending_since is None:
            self.pending_since = at
        if at - self.pending_since >= HOLD:
            self.mode, self.pending_since = wants, None
            return wants
        return None


def p95(values: list[float]) -> float | None:
    if not values:
        return None
    s = sorted(values)
    return s[min(len(s) - 1, math.ceil(0.95 * len(s)) - 1)]


def parse_cpu(quantity: str) -> float:
    """Kubernetes CPU quantity ('12345678n', '250m', '1') in cores."""
    units = {"n": 1e-9, "u": 1e-6, "m": 1e-3}
    if quantity and quantity[-1] in units:
        return float(quantity[:-1]) * units[quantity[-1]]
    return float(quantity)


def service_cpu(metrics: dict[str, Any], app_of: dict[str, str]) -> dict[str, float]:
    """CPU cores per service (the pod's `app` label) from a metrics.k8s.io PodMetricsList."""
    cores: dict[str, float] = defaultdict(float)
    for pod in metrics.get("items", []):
        app = app_of.get(pod["metadata"]["name"])
        if app is None:
            continue
        for c in pod.get("containers", []):
            cores[app] += parse_cpu(c["usage"]["cpu"])
    return dict(cores)


def energy_kwh(cores: float, watts_per_core: float, period: timedelta) -> float:
    return cores * watts_per_core * period.total_seconds() / 3600 / 1000


@dataclass
class Probe:
    slo: str
    ok: bool
    value: float | None


class Kube:
    """The few Kubernetes API calls the controller needs, with its ServiceAccount token."""

    def __init__(self, namespace: str) -> None:
        self.ns = namespace
        token = (SA_DIR / "token").read_text().strip()
        self.client = httpx.Client(
            base_url="https://kubernetes.default.svc",
            headers={"Authorization": f"Bearer {token}"},
            verify=str(SA_DIR / "ca.crt"),
            timeout=10,
        )

    @classmethod
    def in_cluster(cls, namespace: str) -> "Kube | None":
        return cls(namespace) if (SA_DIR / "token").exists() else None

    def max_replicas(self, hpa: str) -> int:
        r = self.client.get(
            f"/apis/autoscaling/v2/namespaces/{self.ns}/horizontalpodautoscalers/{hpa}"
        )
        r.raise_for_status()
        return int(r.json()["spec"]["maxReplicas"])

    def set_max_replicas(self, hpa: str, replicas: int) -> None:
        r = self.client.patch(
            f"/apis/autoscaling/v2/namespaces/{self.ns}/horizontalpodautoscalers/{hpa}",
            json={"spec": {"maxReplicas": replicas}},
            headers={"Content-Type": "application/merge-patch+json"},
        )
        r.raise_for_status()

    def pod_metrics(self) -> dict[str, Any]:
        r = self.client.get(f"/apis/metrics.k8s.io/v1beta1/namespaces/{self.ns}/pods")
        r.raise_for_status()
        return dict(r.json())

    def pods(self) -> list[dict[str, Any]]:
        r = self.client.get(f"/api/v1/namespaces/{self.ns}/pods")
        r.raise_for_status()
        return list(r.json()["items"])


def pod_apps(pods: list[dict[str, Any]]) -> dict[str, str]:
    return {p["metadata"]["name"]: p["metadata"].get("labels", {}).get("app", "") for p in pods}


@dataclass(frozen=True)
class Count:
    started_at: str  # the pod process's start (resets the running total)
    total: int


def request_deltas(
    previous: dict[str, Count], current: dict[str, tuple[str, Count]], since: datetime | None
) -> dict[str, int | None]:
    """Requests per service since the last reading, from each pod's running total (`current`:
    pod -> (service, count)). A pod read before with the same start adds the difference; a pod
    whose process started after the last reading adds its whole total; any other pod (first
    reading after a controller restart) makes the service's figure unknown (None)."""
    out: dict[str, int | None] = {}
    for pod, (service, count) in current.items():
        before = previous.get(pod)
        if before is not None and before.started_at == count.started_at:
            delta: int | None = max(count.total - before.total, 0)
        elif since is not None and datetime.fromisoformat(count.started_at) >= since:
            delta = count.total
        else:
            delta = None
        if service not in out:
            out[service] = delta
        elif out[service] is not None:
            out[service] = None if delta is None else out[service] + delta  # type: ignore[operator]
    return out


class Controller:
    def __init__(self, settings: ControllerSettings, kube: Kube | None) -> None:
        self.s = settings
        self.kube = kube
        self.http = httpx.Client(timeout=10)
        self.conn: psycopg.Connection | None = None
        self.machine = ModeMachine()
        self.max_replicas = settings.normal_max_replicas
        self.last_mode_check = datetime.min.replace(tzinfo=UTC)
        self.last_energy = datetime.min.replace(tzinfo=UTC)
        self.counts: dict[str, Count] = {}
        self.counts_at: datetime | None = None

    # -- database -------------------------------------------------------------------------------
    def db(self) -> psycopg.Connection:
        if self.conn is None or self.conn.closed:
            self.conn = psycopg.connect(
                host=self.s.jobs_db_host,
                user="jobs",
                dbname="airspace",
                password=self.s.jobs_password.get_secret_value(),
                autocommit=True,
            )
        return self.conn

    def resume(self, now: datetime) -> None:
        """Takes the mode over from the last row and applies its cap (a restart keeps eco)."""
        row = (
            self.db()
            .execute("SELECT mode, max_replicas FROM ops.carbon_mode ORDER BY since DESC LIMIT 1")
            .fetchone()
        )
        mode, replicas = (row[0], row[1]) if row else ("normal", self.s.normal_max_replicas)
        self.machine = ModeMachine(mode)
        self.apply(now, mode, replicas, "startup", None)

    def apply(
        self, now: datetime, mode: str, replicas: int, reason: str, intensity: float | None
    ) -> None:
        if self.kube is not None:
            self.kube.set_max_replicas(self.s.hpa_name, replicas)
        self.max_replicas = replicas
        self.db().execute(
            "INSERT INTO ops.carbon_mode (since, mode, reason, intensity_g_kwh, max_replicas)"
            " VALUES (%s, %s, %s, %s, %s)",
            (now, mode, reason, intensity, replicas),
        )
        log.info(
            "mode=%s max_replicas=%s reason=%s intensity=%s", mode, replicas, reason, intensity
        )

    # -- steps ----------------------------------------------------------------------------------
    def probe(self) -> list[Probe]:
        out = []

        def timed(url: str) -> tuple[httpx.Response | None, float]:
            t0 = _time.monotonic()
            try:
                r = self.http.get(url)
            except httpx.HTTPError:
                return None, (_time.monotonic() - t0) * 1000
            return r, (_time.monotonic() - t0) * 1000

        r, ms = timed(f"{self.s.ingest_url}/healthz")
        out.append(Probe("ingest_available", r is not None and r.status_code == 200, ms))
        r, _ = timed(f"{self.s.public_api_url}/api/v1/health")
        age = (
            r.json().get("last_snapshot_age_s") if r is not None and r.status_code == 200 else None
        )
        out.append(Probe("live_fresh", age is not None and age <= FRESH_MAX_AGE_S, age))
        r, ms = timed(f"{self.s.public_api_url}/api/v1/live/snapshot")
        ok = r is not None and r.status_code == 200 and ms <= FAST_MAX_MS
        out.append(Probe("live_fast", ok, ms))
        return out

    def record_probes(self, now: datetime, probes: list[Probe]) -> None:
        with self.db().cursor() as cur:
            cur.executemany(
                "INSERT INTO ops.slo_probes (ts, slo, ok, value) VALUES (%s, %s, %s, %s)"
                " ON CONFLICT DO NOTHING",
                [(now, p.slo, p.ok, p.value) for p in probes],
            )

    def intensity(self) -> float | None:
        try:
            r = self.http.get(f"{self.s.carbon_signal_url}/v1/intensity")
            r.raise_for_status()
            return float(r.json()["intensity_g_kwh"])
        except (httpx.HTTPError, KeyError, ValueError) as exc:
            log.warning("carbon-signal unavailable (%s); mode unchanged", exc)
            return None

    def check_mode(self, now: datetime) -> None:
        value = self.intensity()
        if value is not None:
            new = self.machine.feed(now, value)
            if new is not None:
                replicas = self.s.eco_max_replicas if new == "eco" else self.s.normal_max_replicas
                self.apply(now, new, replicas, "signal", value)
                return
        # A deploy re-applies the HPA manifest (max 3); put the current cap back.
        if self.kube is not None and self.kube.max_replicas(self.s.hpa_name) != self.max_replicas:
            self.kube.set_max_replicas(self.s.hpa_name, self.max_replicas)
            log.info("restored max_replicas=%s on the HPA", self.max_replicas)

    def check_guardrail(self, now: datetime) -> None:
        if self.machine.mode != "eco" or self.max_replicas >= self.s.normal_max_replicas:
            return
        rows = (
            self.db()
            .execute(
                "SELECT value FROM ops.slo_probes WHERE slo = 'live_fast' AND ts > %s"
                " AND value IS NOT NULL",
                (now - GUARDRAIL_WINDOW,),
            )
            .fetchall()
        )
        latency = p95([r[0] for r in rows])
        if latency is not None and latency > FAST_MAX_MS:
            self.apply(now, "eco", self.s.normal_max_replicas, "slo_guardrail", None)

    def record_energy(self, now: datetime) -> None:
        if self.kube is None:
            return
        pods = self.kube.pods()
        cores = service_cpu(self.kube.pod_metrics(), pod_apps(pods))
        requests = self.read_requests(now, pods)
        row = (
            self.db()
            .execute(
                "SELECT intensity_g_kwh FROM ops.carbon_readings WHERE ts <= %s"
                " AND ts > %s - interval '15 minutes' ORDER BY ts DESC LIMIT 1",
                (now, now),
            )
            .fetchone()
        )
        intensity = float(row[0]) if row else None
        with self.db().cursor() as cur:
            for service, c in sorted(cores.items()):
                kwh = energy_kwh(c, self.s.carbon_watts_per_core, ENERGY_EVERY)
                cur.execute(
                    "INSERT INTO ops.service_energy"
                    " (ts, service, cpu_cores, energy_kwh, intensity_g_kwh, gco2e, requests)"
                    " VALUES (%s, %s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING",
                    (now, service, c, kwh, intensity, kwh * intensity if intensity else None,
                     requests.get(service)),
                )  # fmt: skip

    def read_requests(self, now: datetime, pods: list[dict[str, Any]]) -> dict[str, int | None]:
        """Requests each counting service served since the last reading (MK.5)."""
        current: dict[str, tuple[str, Count]] = {}
        for p in pods:
            app = p["metadata"].get("labels", {}).get("app")
            ip = p.get("status", {}).get("podIP")
            if app not in COUNTING_SERVICES or not ip:
                continue
            try:
                body = self.http.get(f"http://{ip}:{COUNT_PORT}/requests").json()
                current[p["metadata"]["name"]] = (app, Count(body["started_at"], body["requests"]))
            except (httpx.HTTPError, KeyError, ValueError) as exc:
                log.warning("request count of %s unavailable: %s", p["metadata"]["name"], exc)
        deltas = request_deltas(self.counts, current, self.counts_at)
        self.counts = {pod: count for pod, (_, count) in current.items()}
        self.counts_at = now
        return deltas

    def tick(self, now: datetime) -> None:
        for name, step in (
            ("probes", lambda: self.record_probes(now, self.probe())),
            ("mode", lambda: self._every_minute(now)),
            ("guardrail", lambda: self.check_guardrail(now)),
            ("energy", lambda: self._every_5_min(now)),
        ):
            try:
                step()
            except Exception:
                log.exception("%s step failed", name)
                if self.conn is not None and self.conn.broken:
                    self.conn = None
        HEARTBEAT.touch()

    def _every_minute(self, now: datetime) -> None:
        if now - self.last_mode_check >= timedelta(minutes=1):
            self.last_mode_check = now
            self.check_mode(now)

    def _every_5_min(self, now: datetime) -> None:
        if now - self.last_energy >= ENERGY_EVERY:
            self.last_energy = now
            self.record_energy(now)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    settings = ControllerSettings()
    kube = Kube.in_cluster(settings.namespace)
    if kube is None:
        log.warning("not in a cluster: the HPA cap and service energy are skipped")
    controller = Controller(settings, kube)
    while True:
        try:
            controller.resume(datetime.now(UTC))
            break
        except Exception:
            log.exception("startup failed; retrying in 30 s")
            _time.sleep(PROBE_EVERY_S)
    while True:
        started = _time.monotonic()
        controller.tick(datetime.now(UTC).replace(microsecond=0))
        _time.sleep(max(0.0, PROBE_EVERY_S - (_time.monotonic() - started)))


if __name__ == "__main__":
    main()
