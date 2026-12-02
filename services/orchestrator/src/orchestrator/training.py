"""`train_eta` (docs/04-pipelines.md#p4--orchestrated-jobs, M4.7).

Weekly Sunday 03:00 run:
1. extract labelled arrivals to a temporary CSV with the safe per-day extractor;
2. train/evaluate LightGBM p10/p50/p90 quantiles with split CQR interval calibration;
3. log the run and model artifacts (`calibration.json` included) to MLflow;
4. evaluate the current champion on the same hold-out window, write `ops.model_runs`, set the
   `challenger` alias, and move `champion` only when the challenger beats both B1 and the
   champion on that hold-out.

The stream-worker prefers `models:/eta@champion` and reloads it every 10 minutes, so a promoted
champion is picked up automatically without a manual copy.
"""

import json
import logging
import os
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import quote

import numpy as np
import pandas as pd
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
from ml.eta.predictor import EtaModel, load_mlflow_champion, load_model
from ml.eta.train import (
    TARGET,
    prepare_frame,
    should_promote,
    split_by_flight,
    train_and_evaluate,
)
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


def evaluate_model_mae_min(model: EtaModel, test_frame: pd.DataFrame) -> float:
    """Compute a model's p50 MAE in minutes on a specific hold-out DataFrame."""
    _, p50, _ = model.predict_frame(test_frame)
    actual = test_frame[TARGET].to_numpy(dtype=float)
    return float(np.mean(np.abs(p50 - actual)) / 60.0)


def _same_holdout_champion_mae(
    test_frame: pd.DataFrame,
    *,
    tracking_uri: str,
    fallback_dir: Path | None = None,
) -> float | None:
    """Score the active champion artifact on the exact same hold-out split (docs/06-ml.md)."""
    champion = load_mlflow_champion(tracking_uri, MODEL_NAME)
    if champion is None and fallback_dir is not None:
        champion = load_model(fallback_dir)
    if champion is None:
        return None
    try:
        return evaluate_model_mae_min(champion, test_frame)
    except Exception:
        log.warning("failed to evaluate champion on the current hold-out", exc_info=True)
        return None


def run_training(
    conn: psycopg.Connection,
    *,
    tick: datetime,
    output_dir: Path,
    db_url: str,
) -> dict[str, object]:
    """Extract, train and log one weekly challenger; returns its metrics."""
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
    _, test_frame = split_by_flight(frame, holdout_start, holdout_end)
    metrics = train_and_evaluate(
        frame,
        holdout_start=holdout_start,
        holdout_end=holdout_end,
        output_dir=output_dir,
    )

    promoted = False
    run_id = f"local-{metrics['model_version']}"
    try:
        run_id, promoted = _log_mlflow(
            metrics,
            output_dir,
            test_frame=test_frame,
            db_champion_mae=_champion_mae(conn),
        )
    except Exception:
        log.warning("MLflow logging failed; keeping the local model run", exc_info=True)
    _record_model_run(conn, metrics, run_id=run_id, promoted=promoted)
    return metrics


def _champion_mae(conn: psycopg.Connection) -> float | None:
    """Fallback baseline from ops.model_runs when no champion artifact can be loaded."""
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
    metrics: dict[str, object],
    output_dir: Path,
    *,
    test_frame: pd.DataFrame,
    db_champion_mae: float | None,
) -> tuple[str, bool]:
    """Log the run/artifact and move the champion alias only if the promotion rule passes."""
    import mlflow
    from mlflow.tracking import MlflowClient

    tracking_uri = os.environ.get("MLFLOW_TRACKING_URI", "http://mlflow:5000")
    fallback_env = os.environ.get("ETA_MODEL_DIR")
    fallback_dir = Path(fallback_env) if fallback_env else None
    same_holdout_mae = _same_holdout_champion_mae(
        test_frame, tracking_uri=tracking_uri, fallback_dir=fallback_dir
    )
    champion_mae = same_holdout_mae if same_holdout_mae is not None else db_champion_mae

    mlflow.set_tracking_uri(tracking_uri)
    mlflow.set_experiment(EXPERIMENT)
    with mlflow.start_run(run_name=str(metrics["model_version"])) as run:
        calibration = metrics.get("calibration")
        cal_method = (
            calibration.get("method", "uncalibrated")
            if isinstance(calibration, dict)
            else "uncalibrated"
        )
        mlflow.log_params(
            {
                "holdout_start": metrics["holdout_start"],
                "holdout_end": metrics["holdout_end"],
                "train_rows": metrics["train_rows"],
                "test_rows": metrics["test_rows"],
                "calibration_method": cal_method,
                "champion_eval_mode": (
                    "same_holdout" if same_holdout_mae is not None else "historical_fallback"
                ),
            }
        )
        logged_metrics = {
            key: float(value)
            for key, value in metrics.items()
            if isinstance(value, (int, float))
            and not isinstance(value, bool)
            and key
            in {
                "model_mae_min",
                "coverage_p10_p90",
                "raw_coverage_p10_p90",
                "mean_interval_width_min",
                "b0_mae_min",
                "b1_mae_min",
            }
        }
        if champion_mae is not None:
            logged_metrics["champion_mae_min"] = champion_mae
        mlflow.log_metrics(logged_metrics)
        mlflow.log_artifacts(str(output_dir), artifact_path="model")

        client = MlflowClient()
        version = mlflow.register_model(f"runs:/{run.info.run_id}/model", MODEL_NAME).version
        client.set_registered_model_alias(MODEL_NAME, "challenger", version)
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
                    "raw_coverage_p10_p90": metrics.get("raw_coverage_p10_p90"),
                    "mean_interval_width_min": metrics.get("mean_interval_width_min"),
                    "interval_calibrated": metrics.get("interval_calibrated", False),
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
