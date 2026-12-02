"""`python -m stream`: run the stream-worker; `python -m stream --once`: catch up once and exit."""

import argparse
import time
from datetime import UTC, datetime
from pathlib import Path

import psycopg
import structlog

from airspace_common.log import configure_logging
from airspace_common.settings import StreamSettings
from ml.eta.predictor import EtaModel, load_mlflow_champion, load_model
from stream.store import PgStore
from stream.worker import process_pending

log = structlog.get_logger()

CHANNEL = "new_snapshot"
# Re-check at least this often, in case a notification was missed.
RECHECK_SECONDS = 60
RECONNECT_SECONDS = 5
# Touched after every check; the container healthcheck fails when it is older than 3 minutes.
HEARTBEAT = Path("/tmp/stream-heartbeat")


def load_eta(settings: StreamSettings) -> EtaModel | None:
    """Prefer the MLflow champion, falling back to the host-mounted model directory."""
    champion = load_mlflow_champion(settings.mlflow_tracking_uri, settings.eta_mlflow_model)
    if champion is not None:
        log.info("eta_champion_loaded", model=settings.eta_mlflow_model)
        return champion
    local = load_model(settings.eta_model_dir)
    if local is not None:
        log.info("eta_local_model_loaded", directory=str(settings.eta_model_dir))
    return local


def run_once(url: str, eta_model: EtaModel | None) -> int:
    with psycopg.connect(url, autocommit=True) as conn:
        return process_pending(PgStore(conn), datetime.now(UTC), eta_model)


def run_forever(url: str, settings: StreamSettings) -> None:
    eta_model = load_eta(settings)
    last_reload = time.monotonic()
    while True:
        try:
            with (
                psycopg.connect(url, autocommit=True) as listen,
                psycopg.connect(url, autocommit=True) as work,
            ):
                listen.execute(f"LISTEN {CHANNEL}")
                log.info("stream_worker_connected")
                store = PgStore(work)
                while True:
                    if time.monotonic() - last_reload >= settings.eta_reload_seconds:
                        candidate = load_eta(settings)
                        if candidate is not None:
                            eta_model = candidate
                        last_reload = time.monotonic()
                    process_pending(store, datetime.now(UTC), eta_model)
                    HEARTBEAT.touch()
                    for _ in listen.notifies(timeout=RECHECK_SECONDS, stop_after=1):
                        pass
        except psycopg.OperationalError:
            log.warning("database_connection_lost", exc_info=True)
            time.sleep(RECONNECT_SECONDS)


def main() -> None:
    parser = argparse.ArgumentParser(prog="stream")
    parser.add_argument("--once", action="store_true", help="process pending snapshots and exit")
    args = parser.parse_args()
    configure_logging("stream-worker")
    settings = StreamSettings()
    url = settings.database_url.get_secret_value()
    if args.once:
        eta_model = load_eta(settings)
        if eta_model is None:
            log.warning("eta_model_not_loaded", directory=str(settings.eta_model_dir))
        log.info("stream_worker_once", snapshots=run_once(url, eta_model))
    else:
        run_forever(url, settings)


if __name__ == "__main__":
    main()
