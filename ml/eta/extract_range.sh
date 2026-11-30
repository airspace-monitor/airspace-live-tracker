#!/usr/bin/env bash
# Extract ETA rows one UTC day at a time and append them to one CSV.
#
#   DATABASE_URL=postgresql://... bash ml/eta/extract_range.sh 2026-11-25 2026-12-01 /tmp/eta_features.csv
#
# Each psql call has:
#   - constant raw.state_vectors bounds (TimescaleDB can skip chunks);
#   - a six-hour margin before the day;
#   - a five-minute statement timeout and no parallel workers.
#
# Run this against a read-only role, not the primary superuser.
set -euo pipefail

if [[ $# -ne 3 ]]; then
  echo "usage: $0 START_UTC END_UTC OUTPUT_CSV" >&2
  exit 2
fi

start=$1
end=$2
output=$3
: "${DATABASE_URL:?set DATABASE_URL}"

if [[ ! "$start" < "$end" ]]; then
  echo "START_UTC must be before END_UTC" >&2
  exit 2
fi

script_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
tmp=$(mktemp)
trap 'rm -f "$tmp"' EXIT

export PGOPTIONS='-c statement_timeout=300000 -c max_parallel_workers_per_gather=0'

: > "$output"
first=1
current=$start
while [[ "$current" < "$end" ]]; do
  next=$(date -u -d "$current +1 day" +%Y-%m-%d)
  echo "extracting $current .. $next" >&2
  psql "$DATABASE_URL" \
    -v ON_ERROR_STOP=1 \
    -v day_start="$current" \
    -v day_end="$next" \
    -f "$script_dir/extract_day.sql" > "$tmp"

  if [[ "$first" -eq 1 ]]; then
    cat "$tmp" >> "$output"
    first=0
  else
    tail -n +2 "$tmp" >> "$output"
  fi
  current=$next
done

echo "wrote $output" >&2
