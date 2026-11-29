"""One `ops.job_runs` row per run (docs/04-pipelines.md#p4--orchestrated-jobs), with the run's
estimated energy and emissions (MK.5, docs/adr/0006-carbon-aware-operations.md).

Energy comes from CodeCarbon in process mode: the A1 VM has no power counters, so it is this
process's CPU load × `carbon_watts_per_core` × cores, plus CodeCarbon's memory estimate. gCO₂e is
that energy × the intensity in `ops.carbon_readings` when the run ends (the simulated signal the
carbon-aware controller acts on), not CodeCarbon's own country figure. Measuring never fails a
run: if CodeCarbon or the reading is unavailable, the columns stay NULL.
"""

import logging
import os
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol

import psycopg

from airspace_common.settings import JobsSettings

log = logging.getLogger(__name__)

READING_MAX_AGE = "15 minutes"  # carbon_readings_record writes every 5 min
# Set by the carbon deferral sensor (MK.6) on runs it launched after their nominal tick.
NOMINAL_TAG = "carbon/nominal_at"


def nominal_at(tags: dict[str, str]) -> datetime | None:
    """The nominal tick of a run the carbon sensor deferred, from its Dagster tags."""
    raw = tags.get(NOMINAL_TAG)
    return datetime.fromisoformat(raw) if raw else None


class EnergyMeter(Protocol):
    def start(self) -> None: ...

    def stop(self) -> float | None:
        """Energy since `start` in kWh, or None when it could not be measured."""


class CodeCarbonMeter:
    def __init__(self, watts_per_core: float) -> None:
        self.watts = watts_per_core * (os.cpu_count() or 1)
        self.tracker: Any = None

    def start(self) -> None:
        try:
            from codecarbon import OfflineEmissionsTracker

            self.tracker = OfflineEmissionsTracker(
                country_iso_code="AUT",  # unused: emissions use our own signal
                tracking_mode="process",
                force_cpu_power=self.watts,
                output_methods=[],
                log_level="error",
                allow_multiple_runs=True,
            )
            self.tracker.start()
        except Exception:
            log.warning("CodeCarbon could not start; energy is not recorded", exc_info=True)
            self.tracker = None

    def stop(self) -> float | None:
        if self.tracker is None:
            return None
        try:
            self.tracker.stop()
            return float(self.tracker.final_emissions_data.energy_consumed)
        except Exception:
            log.warning("CodeCarbon could not stop; energy is not recorded", exc_info=True)
            return None


def gco2e(energy_kwh: float | None, intensity_g_kwh: float | None) -> float | None:
    if energy_kwh is None or intensity_g_kwh is None:
        return None
    return energy_kwh * intensity_g_kwh


@dataclass
class Run:
    conn: psycopg.Connection
    rows_out: int | None = field(default=None)


def _intensity_at(conn: psycopg.Connection, at: datetime | None) -> float | None:
    row = conn.execute(
        "SELECT intensity_g_kwh FROM ops.carbon_readings"
        " WHERE ts <= coalesce(%(at)s, now())"
        f" AND ts > coalesce(%(at)s, now()) - interval '{READING_MAX_AGE}'"
        " ORDER BY ts DESC LIMIT 1",
        {"at": at},
    ).fetchone()
    return float(row[0]) if row else None


def _record_emissions(
    conn: psycopg.Connection, run_id: int, energy: float | None, nominal: datetime | None
) -> None:
    try:
        intensity = _intensity_at(conn, None)
        conn.execute(
            "UPDATE ops.job_runs SET energy_kwh = %s, intensity_g_kwh = %s, gco2e = %s,"
            " nominal_at = %s, nominal_intensity_g_kwh = %s WHERE run_id = %s",
            (
                energy,
                intensity,
                gco2e(energy, intensity),
                nominal,
                _intensity_at(conn, nominal) if nominal else None,
                run_id,
            ),
        )
    except psycopg.Error:
        log.warning("could not record the run's emissions", exc_info=True)


@contextmanager
def recorded_run(
    settings: JobsSettings,
    job: str,
    window_start: datetime,
    window_end: datetime,
    autocommit: bool = False,
    meter: EnergyMeter | None = None,
    nominal: datetime | None = None,
) -> Iterator[Run]:
    """Connects as `jobs`, marks the run `running`, and yields a connection whose work commits
    in one transaction (or statement by statement with `autocommit`, for procedures such as
    `refresh_continuous_aggregate`). The row ends `ok` with `rows_out`, or `failed` with the
    error, and either way with the run's energy and emissions."""
    password = settings.jobs_password.get_secret_value()
    meter = meter or CodeCarbonMeter(settings.carbon_watts_per_core)
    with psycopg.connect(
        host=settings.jobs_db_host,
        user="jobs",
        dbname="airspace",
        password=password,
        autocommit=True,
    ) as log_conn:
        run_id = log_conn.execute(
            "INSERT INTO ops.job_runs (job, window_start, window_end, started_at, status)"
            " VALUES (%s, %s, %s, now(), 'running') RETURNING run_id",
            (job, window_start, window_end),
        ).fetchone()[0]  # type: ignore[index]
        meter.start()
        try:
            with psycopg.connect(
                host=settings.jobs_db_host,
                user="jobs",
                dbname="airspace",
                password=password,
                autocommit=autocommit,
            ) as work_conn:
                run = Run(work_conn)
                yield run
        except Exception as exc:
            log_conn.execute(
                "UPDATE ops.job_runs SET status = 'failed', finished_at = now(), error = %s"
                " WHERE run_id = %s",
                (f"{type(exc).__name__}: {exc}"[:2000], run_id),
            )
            _record_emissions(log_conn, run_id, meter.stop(), nominal)
            raise
        log_conn.execute(
            "UPDATE ops.job_runs SET status = 'ok', finished_at = now(), rows_out = %s"
            " WHERE run_id = %s",
            (run.rows_out, run_id),
        )
        _record_emissions(log_conn, run_id, meter.stop(), nominal)
