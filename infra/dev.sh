#!/bin/bash
# Local dev stack with the synthetic fixture database (M1.17, docs/09-conventions.md).
# Usage: infra/dev.sh [up|stop|wipe]   (default up)
#   up    start the database, migrate, load the fixture if the database is empty, start services
#   stop  stop everything and keep the data
#   wipe  stop everything and delete the dev volumes (the next `up` loads the fixture again)
# Local passwords are generated once into infra/.env.dev (git-ignored).
set -euo pipefail
cd "$(dirname "$0")"

env_file=.env.dev
if [ ! -f "$env_file" ]; then
  for var in POSTGRES AIRSPACE_OWNER INGEST_WRITER STREAM_WORKER JOBS APP_READER LLM_READONLY \
             GRAFANA_READER DAGSTER_DB MLFLOW_DB BACKUP GRAFANA_ADMIN; do
    echo "${var}_PASSWORD=dev-$(head -c 9 /dev/urandom | base64 | tr -dc 'A-Za-z0-9')"
  done > "$env_file"
  echo "wrote infra/$env_file"
fi
dc() { docker compose -p airspace-dev --env-file "$env_file" -f compose.yml -f compose.dev.yml "$@"; }

case "${1:-up}" in
  up)
    dc up -d --wait db
    dc run --rm migrate
    dc run --rm seed
    dc up -d --build --wait ingest-api public-api stream-worker carbon-signal grafana
    echo
    echo "public-api  http://localhost:8001/api/v1/health"
    echo "grafana     http://localhost:3001  (admin, GRAFANA_ADMIN_PASSWORD in infra/$env_file)"
    echo "database    localhost:5432/airspace  (postgres, POSTGRES_PASSWORD in infra/$env_file)"
    echo "web         cd web && VITE_API_PROXY_TARGET=http://localhost:8001 pnpm dev"
    echo "Dagster is not started: add dagster-code dagster-webserver dagster-daemon to run jobs."
    ;;
  stop) dc --profile tools down ;;
  wipe) dc --profile tools down --volumes ;;
  *) echo "usage: infra/dev.sh [up|stop|wipe]" >&2; exit 2 ;;
esac
