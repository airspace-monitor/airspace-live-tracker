"""`train_eta` (docs/04-pipelines.md#p4--orchestrated-jobs, M4.7).

Weekly Sunday 03:00 run:
1. extract labelled arrivals to a temporary CSV with the safe per-day extractor;
2. train/evaluate the LightGBM p10/p50/p90 quantiles;
3. log the run and model artifact to MLflow;
4. write the public `ops.model_runs` row and set the `challenger` alias.

Promotion is deliberately conservative: the `champion` alias only moves when the challenger beats
both B1 and the current champion on the same hold-out. Serving promotion itself remains a manual
deploy step because the stream-worker reads the host model directory.
"""

import json
import logging
import os
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import quote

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
from ml.eta.baselines import last_full_week
from ml.eta.train import prepare_frame, should_promote, train_and_evaluate
from orchestrator.job_runs import recorded_run

log = logging.getLogger(__name__)

MODEL_NAME = "eta"
EXPERIMENT = "eta"
LOOKBACK = timedelta(days=35)
EXTRACT_SCRIPT = Path(os.environ.get("ETA_EXTRACT_SCRIPT", "/app/ml/eta/extract_range.sh"))


def training_window(tick: datetime) -> tuple[datetime, datetime]:
    """The 35 days before the weekly tick, so a Sunday run sees all labelled arrivals."""
    end = tick.astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    return end - LOOKBACK, end


def run_training(
    conn: psycopg.Connection,
    *,
    tick: datetime,
    output_dir: Path,
    db_url: str,
) -> dict[str, object]:
    """Extract, train and log one weekly challenger; returns its metrics."""
    import pandas as pd

    start, end = training_window(tick)
    holdout_start, holdout_end = last_full_week(tick)
    csv_path = Path("/tmp/eta_features.csv")
    env = os.environ.copy()
    env["DATABASE_URL"] = db_url
    log.info("extracting ETA rows %s .. %s", start.date(), end.date())
    subprocess.run(
        [
            "bash",
            str(EXTRACT_SCRIPT),
            start.date().isoformat(),
            end.date().isoformat(),
            str(csv_path),
        ],
        check=True,
        env=env,
    )
    frame = prepare_frame(pd.read_csv(csv_path))
    metrics = train_and_evaluate(
        frame,
        holdout_start=holdout_start,
        holdout_end=holdout_end,
        output_dir=output_dir,
    )

    promoted = False
    run_id = f"local-{metrics['model_version']}"
    try:
        run_id, promoted = _log_mlflow(metrics, output_dir, _champion_mae(conn))
    except Exception:
        log.warning("MLflow logging failed; keeping the local model run", exc_info=True)
    _record_model_run(conn, metrics, run_id=run_id, promoted=promoted)
    return metrics


def _champion_mae(conn: psycopg.Connection) -> float | None:
    """The best promoted run already recorded in the public model-run table."""
    row = conn.execute(
        """
        SELECT min((metrics->>'model_mae_min')::double precision)
        FROM ops.model_runs
        WHERE model = %s AND promoted
        """,
        (MODEL_NAME,),
    ).fetchone()
    return float(row[0]) if row and row[0] is not None else None


def _log_mlflow(
    metrics: dict[str, object], output_dir: Path, champion_mae: float | None
) -> tuple[str, bool]:
    """Log the run/artifact and move the champion alias only if the promotion rule passes."""
    import mlflow
    from mlflow.tracking import MlflowClient

    tracking_uri = os.environ.get("MLFLOW_TRACKING_URI", "http://mlflow:5000")
    mlflow.set_tracking_uri(tracking_uri)
    mlflow.set_experiment(EXPERIMENT)
    with mlflow.start_run(run_name=str(metrics["model_version"])) as run:
        mlflow.log_params(
            {
                "holdout_start": metrics["holdout_start"],
                "holdout_end": metrics["holdout_end"],
                "train_rows": metrics["train_rows"],
                "test_rows": metrics["test_rows"],
            }
        )
        mlflow.log_metrics(
            {
                key: float(value)
                for key, value in metrics.items()
                if isinstance(value, (int, float))
                and key in {"model_mae_min", "coverage_p10_p90", "b0_mae_min", "b1_mae_min"}
            }
        )
        mlflow.log_artifacts(str(output_dir), artifact_path="model")

        client = MlflowClient()
        version = mlflow.register_model(f"runs:/{run.info.run_id}/model", MODEL_NAME).version
        client.set_registered_model_alias(MODEL_NAME, "challenger", version)
        mlflow_champion_mae: float | None = None
        try:
            champion = client.get_model_version_by_alias(MODEL_NAME, "champion")
            source = champion.source
            if source.startswith("runs:/"):
                mlflow_champion_mae = float(
                    client.get_run(source.split("/")[1]).data.metrics["model_mae_min"]
                )
        except Exception:
            mlflow_champion_mae = None
        if mlflow_champion_mae is not None:
            champion_mae = (
                mlflow_champion_mae
                if champion_mae is None
                else min(champion_mae, mlflow_champion_mae)
            )
        promoted = should_promote(
            challenger_mae=float(metrics["model_mae_min"]),
            champion_mae=champion_mae,
            b1_mae=float(metrics["b1_mae_min"]) if metrics.get("b1_mae_min") else None,
        )
        if promoted:
            client.set_registered_model_alias(MODEL_NAME, "champion", version)
        return run.info.run_id, promoted


def _record_model_run(
    conn: psycopg.Connection, metrics: dict[str, object], *, run_id: str, promoted: bool
) -> None:
    data_start = datetime.fromisoformat(str(metrics["data_start"]).replace("Z", "+00:00"))
    data_end = datetime.fromisoformat(str(metrics["data_end"]).replace("Z", "+00:00"))
    trained_at = datetime.now(UTC)
    conn.execute(
        """
        INSERT INTO ops.model_runs
          (model, version, trained_at, data_start, data_end, metrics, baseline_metrics,
           promoted, mlflow_run_id)
        VALUES (%s, %s, %s, %s, %s, %s::jsonb, %s::jsonb, %s, %s)
        ON CONFLICT (model, version) DO UPDATE SET
          trained_at = excluded.trained_at, metrics = excluded.metrics,
          baseline_metrics = excluded.baseline_metrics, promoted = excluded.promoted,
          mlflow_run_id = excluded.mlflow_run_id
        """,
        (
            MODEL_NAME,
            metrics["model_version"],
            trained_at,
            data_start,
            data_end,
            json.dumps(
                {
                    "model_mae_min": metrics["model_mae_min"],
                    "coverage_p10_p90": metrics["coverage_p10_p90"],
                    "train_rows": metrics["train_rows"],
                    "test_rows": metrics["test_rows"],
                }
            ),
            json.dumps(
                {
                    "b0_mae_min": metrics["b0_mae_min"],
                    "b1_mae_min": metrics["b1_mae_min"],
                }
            ),
            promoted,
            run_id,
        ),
    )


class TrainEtaConfig(Config):
    """The Sunday tick to train for (ISO 8601 with a UTC offset)."""

    window_end: str
    output_dir: str = "/tmp/eta-model"


@op
def train_eta_op(context: OpExecutionContext, config: TrainEtaConfig) -> None:
    tick = datetime.fromisoformat(config.window_end)
    settings = JobsSettings()
    start, end = training_window(tick)
    db_url = (
        "postgresql://jobs:"
        + quote(settings.jobs_password.get_secret_value(), safe="")
        + f"@{settings.jobs_db_host}:5432/airspace"
    )
    with recorded_run(settings, "train_eta", start, end, autocommit=True) as run:
        metrics = run_training(
            run.conn, tick=tick, output_dir=Path(config.output_dir), db_url=db_url
        )
        run.rows_out = int(metrics["test_rows"])
    context.log.info(
        "trained %s: p50 %.3f min, B1 %.3f min",
        metrics["model_version"],
        metrics["model_mae_min"],
        metrics["b1_mae_min"] or float("nan"),
    )


@job(description="Weekly ETA extraction, training, MLflow logging and challenger promotion.")
def train_eta() -> None:
    train_eta_op()


@schedule(
    job=train_eta,
    cron_schedule="0 3 * * 0",
    execution_timezone="UTC",
    default_status=DefaultScheduleStatus.RUNNING,
)
def train_eta_schedule(context: ScheduleEvaluationContext) -> RunRequest:
    tick = (context.scheduled_execution_time or datetime.now(UTC)).astimezone(UTC)
    return RunRequest(
        run_key=tick.isoformat(),
        run_config={"ops": {"train_eta_op": {"config": {"window_end": tick.isoformat()}}}},
    )
