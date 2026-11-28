"""`destination_inference` (docs/04-pipelines.md): route-lookup destinations for active flights.

Every 5 minutes, join each `core.flights` row with `status = 'active'` and a non-NULL callsign to
`ref.callsign_routes`, keep the three destinations with the largest historical share, and write
them to `ml.dest_predictions` as `method = 'route_lookup'`. Re-running the same tick updates the
same `(flight_id, predicted_at)` row, so the job is idempotent.

This is not the M4.10 accuracy evaluation and not the stretch kinematic re-ranker.
"""

from datetime import UTC, datetime, timedelta

import psycopg
from dagster import (
    Config,
    DefaultScheduleStatus,
    OpExecutionContext,
    RunRequest,
    ScheduleEvaluationContext,
    job,
    op,
    schedule,
)

from airspace_common.settings import JobsSettings
from orchestrator.job_runs import recorded_run

STEP = timedelta(minutes=5)
MODEL_VERSION = "route_lookup@1"

DESTINATION_SQL = """
WITH ranked AS (
  SELECT f.flight_id, f.icao24, r.destination, r.share,
         row_number() OVER (
           PARTITION BY f.flight_id
           ORDER BY r.share DESC, r.destination
         ) AS rank
  FROM core.flights f
  JOIN ref.callsign_routes r ON r.callsign = f.callsign
  WHERE f.status = 'active'
    AND f.callsign IS NOT NULL
)
INSERT INTO ml.dest_predictions
  (predicted_at, flight_id, icao24, candidates, method, model_version)
SELECT %s, flight_id, icao24,
       jsonb_agg(
         jsonb_build_object('icao', destination, 'p', share)
         ORDER BY rank
       ),
       'route_lookup', %s
FROM ranked
WHERE rank <= 3
GROUP BY flight_id, icao24
ON CONFLICT (flight_id, predicted_at) DO UPDATE SET
  icao24 = excluded.icao24,
  candidates = excluded.candidates,
  method = excluded.method,
  model_version = excluded.model_version
"""


def infer(conn: psycopg.Connection, at: datetime) -> int:
    """Write the top-3 route-lookup destinations for every active flight; return row count."""
    return conn.execute(DESTINATION_SQL, (at, MODEL_VERSION)).rowcount


class DestinationWindow(Config):
    """The tick whose active flights are predicted (ISO 8601 with a UTC offset)."""

    window_end: str


@op
def destination_inference_op(context: OpExecutionContext, config: DestinationWindow) -> None:
    end = datetime.fromisoformat(config.window_end)
    settings = JobsSettings()
    with recorded_run(settings, "destination_inference", end - STEP, end) as run:
        run.rows_out = infer(run.conn, end)
    context.log.info(f"wrote {run.rows_out} destination predictions")


@job(description="Route-lookup top-3 destinations for active flights into ml.dest_predictions.")
def destination_inference() -> None:
    destination_inference_op()


def window_for_tick(tick: datetime) -> datetime:
    """The UTC tick is the prediction timestamp."""
    return tick.astimezone(UTC)


@schedule(
    job=destination_inference,
    # One minute after the sessionizer's */5 run, so it sees the latest active flights.
    cron_schedule="1-59/5 * * * *",
    execution_timezone="UTC",
    default_status=DefaultScheduleStatus.RUNNING,
)
def destination_inference_schedule(context: ScheduleEvaluationContext) -> RunRequest:
    tick = window_for_tick(context.scheduled_execution_time or datetime.now(UTC))
    return RunRequest(
        run_key=tick.isoformat(),
        run_config={
            "ops": {
                "destination_inference_op": {
                    "config": {"window_end": tick.isoformat()},
                }
            }
        },
    )
