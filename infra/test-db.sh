#!/bin/bash
# Applies all migrations to a throwaway database and runs db/tests. Never touches the real data volume.
set -euo pipefail
cd "$(dirname "$0")"

env_file=$(mktemp)
for var in POSTGRES AIRSPACE_OWNER INGEST_WRITER STREAM_WORKER JOBS APP_READER LLM_READONLY GRAFANA_READER DAGSTER_DB MLFLOW_DB BACKUP GRAFANA_ADMIN; do
  echo "${var}_PASSWORD=test" >> "$env_file"
done
echo "INGEST_HOST_PORT=18000" >> "$env_file"  # the real ingest-api may be using 8000
echo "DAGSTER_HOST_PORT=13000" >> "$env_file"
echo "API_HOST_PORT=18001" >> "$env_file"
echo "GRAFANA_HOST_PORT=13001" >> "$env_file"
# The backup job writes to a local directory instead of R2.
{ echo "R2_RCLONE_TYPE=local"; echo "BACKUP_BUCKET=/tmp/r2/airspace-backup"; echo "ARCHIVE_BUCKET=/tmp/r2/airspace-archive"; } >> "$env_file"
dc() { docker compose -p airspace-test --env-file "$env_file" -f compose.yml "$@"; }
cleanup() { dc --profile tools down -v --remove-orphans >/dev/null 2>&1; rm -f "$env_file"; }
trap cleanup EXIT

dc up -d --wait db
dc run --rm migrate
# Applying again must be a no-op.
dc run --rm migrate
dc exec -T db psql -U postgres -d airspace -q -f - < ../db/tests/test_schema.sql

dc build ingest-api
dc up -d --wait ingest-api
key=$(dc run --rm -T ingest-admin add-collector --id smoke-01 --owner test)
dc exec -T -e COLLECTOR_KEY="$key" ingest-api python - < ../db/tests/ingest_smoke.py

# public-api: the image starts, turns healthy and answers as app_reader.
dc build public-api
dc up -d --wait public-api
dc exec -T public-api python -c "import urllib.request as u; u.urlopen('http://127.0.0.1:8001/api/v1/stats', timeout=10)"
echo "public-api smoke test passed"

# Dagster: the webserver loads the `airspace` code location from dagster-code.
dc build dagster-code
dc up -d --wait dagster-code dagster-webserver dagster-daemon
dc exec -T dagster-webserver python - < ../services/orchestrator/tests/smoke_webserver.py
# The tests below run jobs directly; the daemon's schedules would race them (a gap check firing
# between two inserts records a real gap), so it stops once it has started cleanly.
dc stop dagster-daemon >/dev/null

# collector_gap_check: test-01 succeeds at 12:00 and 12:01:30, misses 12:03:00-12:07:30 (4 slots)
# and succeeds again at 12:09:00. Two runs of the same window give one event and two job_runs rows.
dc exec -T db psql -U postgres -d airspace -q -v ON_ERROR_STOP=1 <<'SQL'
INSERT INTO ops.ingest_batches (batch_id, collector_id, query_kind, requested_at, snapshot_time, http_status) VALUES
  ('00000000-0000-7000-8000-0000000000a1', 'test-01', 'states_global', '2026-10-30 12:01:31Z', '2026-10-30 12:01:30Z', 200),
  ('00000000-0000-7000-8000-0000000000a2', 'test-01', 'states_global', '2026-10-30 12:03:01Z', NULL, 0),
  ('00000000-0000-7000-8000-0000000000a3', 'test-01', 'states_global', '2026-10-30 12:09:02Z', '2026-10-30 12:09:00Z', 200);
SQL
gap_config='{"ops": {"collector_gap_check_op": {"config": {"window_start": "2026-10-30T12:00:00+00:00", "window_end": "2026-10-30T12:10:30+00:00"}}}}'
echo "$gap_config" | dc exec -T dagster-code sh -c 'cat > /tmp/gap_window.yaml'  # JSON is YAML
for _ in 1 2; do
  dc exec -T dagster-code dagster job execute -m orchestrator.definitions -j collector_gap_check \
    -c /tmp/gap_window.yaml >/dev/null
done
dc exec -T db psql -U postgres -d airspace -v ON_ERROR_STOP=1 -q <<'SQL'
DO $$
BEGIN
  -- The daemon's own schedule may also run during the test, so only this window is checked.
  IF (SELECT array_agg(dedupe_key) FROM core.events WHERE dedupe_key LIKE 'collector_gap:test-01:%'
        AND ts >= '2026-10-30 12:00Z' AND ts < '2026-10-30 12:10:30Z')
     IS DISTINCT FROM ARRAY['collector_gap:test-01:2026-10-30T12:03:00Z'] THEN
    RAISE EXCEPTION 'expected exactly one gap event for test-01 at 12:03:00';
  END IF;
  IF (SELECT count(*) FROM ops.job_runs WHERE job = 'collector_gap_check' AND status = 'ok'
        AND window_start = '2026-10-30 12:00Z' AND window_end = '2026-10-30 12:10:30Z') <> 2 THEN
    RAISE EXCEPTION 'expected two ok collector_gap_check job_runs rows for the test window';
  END IF;
END $$;
SQL
echo "collector_gap_check test passed"

# OurAirports seed (M1.18): load the fixture twice as `jobs`; re-running changes nothing.
for _ in 1 2; do
  dc run --rm -T -v "$(cd .. && pwd)/db:/db:ro" dagster-code \
    python /db/seeds/ourairports.py --from-dir /db/tests/ourairports
done
dc exec -T db psql -U postgres -d airspace -v ON_ERROR_STOP=1 -q <<'SQL'
DO $$
BEGIN
  IF (SELECT array_agg(icao ORDER BY icao) FROM ref.airports) <> ARRAY['LHBP', 'LOAN', 'LOWW', 'LZIB'] THEN
    RAISE EXCEPTION 'unexpected ref.airports rows';
  END IF;
  IF (SELECT array_agg(icao ORDER BY icao) FROM ref.airports WHERE is_target) <> ARRAY['LHBP', 'LOWW', 'LZIB'] THEN
    RAISE EXCEPTION 'target airports not flagged';
  END IF;
  IF (SELECT round(ST_Distance(geom, ST_MakePoint(16.5697, 48.110298)::geography)) FROM ref.airports WHERE icao = 'LOWW') <> 0 THEN
    RAISE EXCEPTION 'LOWW geom does not match lat/lon';
  END IF;
  IF (SELECT count(*) FROM ref.runways) <> 3 THEN
    RAISE EXCEPTION 'expected 3 runways';
  END IF;
END $$;
SQL
echo "ourairports seed test passed"

# ref_refresh (M3.1) from the fixture files. The airports and runways match the seed above, so the
# first run only adds 4 aircraft, 3 airlines and 3 countries; a second run changes nothing; a third
# with one aircraft gone upstream deletes it. H3 cells get the fixture countries only.
ref_run() {  # $1 = source dir, $2 = optional shell setup run first
  dc run --rm -T -v "$(cd .. && pwd)/db:/db:ro" -e REF_SOURCE_DIR="$1" dagster-code \
    sh -c "${2:-true} && dagster job execute -m orchestrator.definitions -j ref_refresh >/dev/null"
}
ref_run /db/tests/refdata
ref_run /db/tests/refdata
ref_run /tmp/ref "cp -r /db/tests/refdata /tmp/ref && sed -i '/^.4b1805/d' /tmp/ref/aircraft.csv"
dc exec -T db psql -U postgres -d airspace -v ON_ERROR_STOP=1 -q <<'SQL'
DO $$
BEGIN
  IF (SELECT array_agg(rows_out ORDER BY run_id) FROM ops.job_runs WHERE job = 'ref_refresh' AND status = 'ok')
     IS DISTINCT FROM ARRAY[10, 0, 1] THEN
    RAISE EXCEPTION 'expected ref_refresh runs changing 10, 0, then 1 rows';
  END IF;
  IF (SELECT array_agg(icao24 ORDER BY icao24) FROM ref.aircraft) IS DISTINCT FROM ARRAY['000000', '3b7d41', '440017'] THEN
    RAISE EXCEPTION 'unexpected ref.aircraft rows';
  END IF;
  IF (SELECT (registration, operator_icao)::text FROM ref.aircraft WHERE icao24 = '440017') <> '(OE-LBM,AUA)' THEN
    RAISE EXCEPTION 'the latest aircraft row did not win';
  END IF;
  IF (SELECT array_agg(icao ORDER BY icao) FROM ref.airlines) IS DISTINCT FROM ARRAY['AUA', 'DLH', 'SWR'] THEN
    RAISE EXCEPTION 'unexpected ref.airlines rows';
  END IF;
  IF (SELECT array_agg(iso_a2 ORDER BY iso_a2) FROM ref.countries) IS DISTINCT FROM ARRAY['AT', 'FR', 'SK'] THEN
    RAISE EXCEPTION 'unexpected ref.countries rows';
  END IF;
  IF NOT (SELECT ST_Covers(geom, ST_MakePoint(16.5697, 48.110298)::geography) FROM ref.countries WHERE iso_a2 = 'AT') THEN
    RAISE EXCEPTION 'LOWW is not inside the AT fixture polygon';
  END IF;
  IF (SELECT array_agg(DISTINCT iso_a2 ORDER BY iso_a2) FROM ref.h3_r4_country) IS DISTINCT FROM ARRAY['AT', 'FR', 'SK'] THEN
    RAISE EXCEPTION 'h3_r4_country should only map cells to the fixture countries';
  END IF;
  IF (SELECT count(*) FROM ref.h3_r4_country WHERE iso_a2 = 'AT') < 20 THEN
    RAISE EXCEPTION 'too few AT cells in h3_r4_country';
  END IF;
  IF (SELECT count(*) FROM ref.airports WHERE is_target) <> 3 OR (SELECT count(*) FROM ref.runways) <> 3 THEN
    RAISE EXCEPTION 'airports or runways changed';
  END IF;
END $$;
SQL
echo "ref_refresh test passed"

# stream-worker (M2.2): live snapshots relative to now, announced with NOTIFY as ingest does.
# e00001 squawks 7700 over Hungary 4 times (one event, keyed by its first observation); e00002
# squawks outside the Europe box and e00003 only twice (no events, D14); e00004 descends and
# then climbs near LOWW (one go-around, not a second one for the continued climb). The ingest
# smoke test's live snapshot may be newer than these, so the progress row is reset first.
dc build stream-worker
dc up -d --wait stream-worker
dc exec -T db psql -U postgres -d airspace -q -v ON_ERROR_STOP=1 <<'SQL'
BEGIN;
UPDATE ops.stream_state SET last_snapshot_time = '-infinity';
WITH t AS (SELECT k, date_trunc('second', now()) - (6 - k) * interval '60 seconds' AS ts
           FROM generate_series(0, 5) k)
INSERT INTO raw.state_vectors (snapshot_time, icao24, batch_id, time_position, lat, lon,
                               baro_altitude_m, on_ground, vertical_rate_ms, squawk, callsign)
SELECT t.ts, a.icao24, '00000000-0000-7000-8000-0000000000c1', t.ts, a.lat, a.lon, a.alt, false,
       a.vr, a.squawk, a.callsign
FROM t JOIN (VALUES
  ('e00001', 0, 47.5, 19.0, 9000, 0, '7700', 'WZZ1'), ('e00001', 1, 47.5, 19.1, 9000, 0, '7700', 'WZZ1'),
  ('e00001', 2, 47.5, 19.2, 9000, 0, '7700', 'WZZ1'), ('e00001', 3, 47.5, 19.3, 9000, 0, '7700', 'WZZ1'),
  ('e00002', 0, 30.0, 19.0, 9000, 0, '7700', 'XYZ2'), ('e00002', 1, 30.0, 19.1, 9000, 0, '7700', 'XYZ2'),
  ('e00002', 2, 30.0, 19.2, 9000, 0, '7700', 'XYZ2'), ('e00002', 3, 30.0, 19.3, 9000, 0, '7700', 'XYZ2'),
  ('e00003', 2, 47.6, 19.5, 9000, 0, '7600', 'WZZ3'), ('e00003', 3, 47.6, 19.6, 9000, 0, '7600', 'WZZ3'),
  ('e00004', 1, 48.13, 16.60, 600, -1, '1000', 'AUA478'), ('e00004', 2, 48.13, 16.60, 400, -4, '1000', 'AUA478'),
  ('e00004', 3, 48.13, 16.61, 450, 6, '1000', 'AUA478'), ('e00004', 4, 48.14, 16.62, 600, 7, '1000', 'AUA478'),
  ('e00005', 5, 47.0, 18.0, 10000, 0, '2000', 'WZZ5')
) AS a(icao24, k, lat, lon, alt, vr, squawk, callsign) USING (k);
NOTIFY new_snapshot;
COMMIT;
SQL
stream_events() {
  dc exec -T db psql -U postgres -d airspace -A -t -c \
    "SELECT string_agg(kind || ':' || icao24, ',' ORDER BY kind, icao24) FROM core.events WHERE icao24 LIKE 'e0000%'"
}
for _ in $(seq 30); do
  [ "$(stream_events)" = "go_around:e00004,squawk_7700:e00001" ] && break
  sleep 1
done
[ "$(stream_events)" = "go_around:e00004,squawk_7700:e00001" ] || dc logs stream-worker | tail -30
dc exec -T stream-worker python -m stream --once >/dev/null
dc exec -T db psql -U postgres -d airspace -v ON_ERROR_STOP=1 -q <<'SQL'
DO $$
DECLARE first_obs timestamptz := (SELECT min(snapshot_time) FROM raw.state_vectors WHERE icao24 = 'e00001');
BEGIN
  IF (SELECT array_agg(dedupe_key ORDER BY dedupe_key) FROM core.events WHERE icao24 LIKE 'e0000%')
     IS DISTINCT FROM ARRAY[
       'go_around:e00004:' || to_char((SELECT snapshot_time FROM raw.state_vectors WHERE icao24 = 'e00004' AND vertical_rate_ms = 6) AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"'),
       'squawk_7700:e00001:' || to_char(first_obs AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"')] THEN
    RAISE EXCEPTION 'unexpected stream events: %',
      (SELECT array_agg(dedupe_key) FROM core.events WHERE icao24 LIKE 'e0000%');
  END IF;
  IF (SELECT title FROM core.events WHERE kind = 'go_around' AND icao24 = 'e00004') <> 'Go-around at LOWW (AUA478)' THEN
    RAISE EXCEPTION 'unexpected go-around title';
  END IF;
  IF (SELECT last_snapshot_time FROM ops.stream_state)
     < (SELECT max(snapshot_time) FROM raw.state_vectors WHERE icao24 LIKE 'e0000%') THEN
    RAISE EXCEPTION 'ops.stream_state did not advance to the newest snapshot';
  END IF;
END $$;
SQL
echo "stream-worker test passed"

# Aggregates (M1.10): a batch received now for 2026-10-29 10:00 is late, so agg_backfill_refresh
# materialises that day. Only airborne rows with an H3 cell count; app_reader can read the result.
dc exec -T db psql -U postgres -d airspace -q -v ON_ERROR_STOP=1 <<'SQL'
INSERT INTO ops.ingest_batches (batch_id, collector_id, query_kind, requested_at, snapshot_time, http_status)
VALUES ('00000000-0000-7000-8000-0000000000b1', 'test-01', 'states_global', '2026-10-29 10:00:01Z', '2026-10-29 10:00:00Z', 200);
INSERT INTO raw.state_vectors (snapshot_time, icao24, batch_id, h3_r4, on_ground, baro_altitude_m, vertical_rate_ms) VALUES
  ('2026-10-29 10:00Z', 'a00001', '00000000-0000-7000-8000-0000000000b1', 595183493020581887, false, 10000, -5),
  ('2026-10-29 10:00Z', 'a00002', '00000000-0000-7000-8000-0000000000b1', 595183493020581887, false, 8000, 0),
  ('2026-10-29 10:00Z', 'a00003', '00000000-0000-7000-8000-0000000000b1', 595183493020581887, true, 200, 0),
  ('2026-10-29 10:00Z', 'a00004', '00000000-0000-7000-8000-0000000000b1', NULL, false, 9000, 0);
SQL
agg_window="{\"ops\": {\"agg_backfill_refresh_op\": {\"config\": {\"window_start\": \"$(date -u -d '-1 hour' +%FT%T+00:00)\", \"window_end\": \"$(date -u -d '+1 minute' +%FT%T+00:00)\"}}}}"
echo "$agg_window" | dc exec -T dagster-code sh -c 'cat > /tmp/agg_window.yaml'
dc exec -T dagster-code dagster job execute -m orchestrator.definitions -j agg_backfill_refresh \
  -c /tmp/agg_window.yaml >/dev/null
dc exec -T db psql -U postgres -d airspace -v ON_ERROR_STOP=1 -q <<'SQL'
DO $$
DECLARE r record;
BEGIN
  SELECT * INTO r FROM agg.traffic_h3_15m WHERE bucket = '2026-10-29 10:00Z';
  IF r IS NULL OR r.n_obs <> 2 OR r.avg_alt_m <> 9000 OR r.n_descending <> 1 THEN
    RAISE EXCEPTION 'unexpected agg.traffic_h3_15m row: %', r;
  END IF;
  IF (SELECT n_global_snapshots FROM agg.coverage_15m WHERE bucket = '2026-10-29 10:00Z') <> 1 THEN
    RAISE EXCEPTION 'agg.coverage_15m should count one snapshot';
  END IF;
  IF EXISTS (SELECT 1 FROM ops.job_runs WHERE job = 'agg_backfill_refresh' AND status <> 'ok') THEN
    RAISE EXCEPTION 'agg_backfill_refresh did not finish ok';
  END IF;
END $$;
SET ROLE app_reader;
SELECT count(*) FROM agg.traffic_h3_15m;
SELECT count(*) FROM agg.coverage_15m;
RESET ROLE;
SQL
echo "aggregates test passed"

# carbon_readings_record (MK.4): with a demo override set on carbon-signal, a run stores the
# override; replaying the window after the override is cleared keeps the first reading.
dc build carbon-signal
dc up -d --wait carbon-signal
signal() { dc exec -T carbon-signal python -c "import sys, urllib.request as u; r = u.Request('http://127.0.0.1:8002/v1/override', data=sys.argv[2].encode() or None, method=sys.argv[1], headers={'Content-Type': 'application/json'}); u.urlopen(r, timeout=5)" "$@"; }
signal PUT '{"intensity_g_kwh": 420}'
now_s=$(date -u +%s)
carbon_window="{\"ops\": {\"carbon_readings_record_op\": {\"config\": {\"window_start\": \"$(date -u -d "@$((now_s - 300))" +%FT%T+00:00)\", \"window_end\": \"$(date -u -d "@$now_s" +%FT%T+00:00)\"}}}}"
echo "$carbon_window" | dc exec -T dagster-code sh -c 'cat > /tmp/carbon_window.yaml'
dc exec -T dagster-code dagster job execute -m orchestrator.definitions -j carbon_readings_record \
  -c /tmp/carbon_window.yaml >/dev/null
signal DELETE ''
dc exec -T dagster-code dagster job execute -m orchestrator.definitions -j carbon_readings_record \
  -c /tmp/carbon_window.yaml >/dev/null
dc exec -T db psql -U postgres -d airspace -v ON_ERROR_STOP=1 -q <<'SQL'
DO $$
BEGIN
  IF (SELECT array_agg((intensity_g_kwh, source)::text) FROM ops.carbon_readings)
     IS DISTINCT FROM ARRAY['(420,override)'] THEN
    RAISE EXCEPTION 'expected one override reading of 420';
  END IF;
  IF (SELECT count(*) FROM ops.job_runs WHERE job = 'carbon_readings_record' AND status = 'ok') <> 2 THEN
    RAISE EXCEPTION 'expected two ok carbon_readings_record runs';
  END IF;
END $$;
SQL
echo "carbon_readings_record test passed"

# metar_fetch (M2.3) against a local stand-in for aviationweather.gov (a static file; the query is
# ignored). Only target stations inside the window are stored; a replay writes nothing; a corrected
# report replaces the stored one.
metar_fixture() {  # $1 = window end (unix s), $2 = LOWW raw text
  dc exec -T dagster-code python - "$1" "$2" <<'PY'
import json, os, sys
end, loww = int(sys.argv[1]), sys.argv[2]
rec = lambda icao, t, raw: {"icaoId": icao, "obsTime": t, "rawOb": raw, "wdir": 100, "wspd": 7,
    "temp": 2, "dewp": -4, "altim": 1018, "clouds": [{"cover": "BKN", "base": 3000}], "fltCat": "MVFR"}
records = [
    rec("LOWW", end - 1800, loww),
    rec("LZIB", end - 3600, "METAR LZIB 0000Z 08011KT 0800 FG BKN030 02/M03 Q1020"),
    rec("EDDM", end - 1800, "METAR EDDM 0000Z 10007KT 9999 BKN030 02/M04 Q1018"),  # not a target
    rec("LOWW", end - 4 * 3600, loww),                                               # before the window
]
os.makedirs("/tmp/metar", exist_ok=True)
json.dump(records, open("/tmp/metar/metar.json", "w"))
PY
}
now_s=$(date -u +%s)
metar_window="{\"ops\": {\"metar_fetch_op\": {\"config\": {\"window_start\": \"$(date -u -d "@$((now_s - 10800))" +%FT%T+00:00)\", \"window_end\": \"$(date -u -d "@$now_s" +%FT%T+00:00)\"}}}}"
echo "$metar_window" | dc exec -T dagster-code sh -c 'cat > /tmp/metar_window.yaml'
metar_run() {
  dc exec -T -e METAR_URL=http://127.0.0.1:8765/metar.json dagster-code \
    dagster job execute -m orchestrator.definitions -j metar_fetch -c /tmp/metar_window.yaml >/dev/null
}
metar_fixture "$now_s" "METAR LOWW 0000Z 10007KT 9999 BKN030 02/M04 Q1018"
dc exec -d dagster-code python -m http.server 8765 --bind 127.0.0.1 --directory /tmp/metar
metar_run
metar_run
metar_fixture "$now_s" "METAR COR LOWW 0000Z 10007KT 9999 BKN030 02/M04 Q1018"
metar_run
dc exec -T db psql -U postgres -d airspace -v ON_ERROR_STOP=1 -q <<'SQL'
DO $$
BEGIN
  IF (SELECT array_agg(station ORDER BY station) FROM core.metar) IS DISTINCT FROM ARRAY['LOWW', 'LZIB'] THEN
    RAISE EXCEPTION 'expected one LOWW and one LZIB report';
  END IF;
  IF (SELECT raw_text FROM core.metar WHERE station = 'LOWW') NOT LIKE 'METAR COR %' THEN
    RAISE EXCEPTION 'the corrected LOWW report did not replace the first one';
  END IF;
  IF (SELECT (visibility_m, ceiling_m, wind_speed_ms, flight_category)::text FROM core.metar WHERE station = 'LZIB')
     IS DISTINCT FROM '(800,914,3.6,MVFR)' THEN
    RAISE EXCEPTION 'LZIB not stored in SI units';
  END IF;
  IF (SELECT array_agg(rows_out ORDER BY run_id) FROM ops.job_runs WHERE job = 'metar_fetch' AND status = 'ok')
     IS DISTINCT FROM ARRAY[2, 0, 1] THEN
    RAISE EXCEPTION 'expected metar_fetch runs writing 2, 0, then 1 rows';
  END IF;
END $$;
SQL
echo "metar_fetch test passed"

# flights_sessionizer (M3.3) on a past window, so the watermark (~ now - 10 min) closes and
# finalises everything. Every 90 s from 08:00: f00001 cruises far away until 08:10 (lost);
# f00002 approaches LOWW, lands at 08:07:30 and taxis until 08:12 (completed, observed arrival);
# f00003 only sits on the ground at LZIB (no flight, D16); f00004 waits at LOWW and takes off at
# 08:21:00 (observed departure). Replaying the window writes nothing.
dc exec -T db psql -U postgres -d airspace -q -v ON_ERROR_STOP=1 <<'SQL'
INSERT INTO raw.state_vectors (snapshot_time, icao24, batch_id, time_position, lat, lon,
                               baro_altitude_m, on_ground, callsign)
SELECT t, p.icao24, '00000000-0000-7000-8000-0000000000f1', t, p.lat, p.lon, p.alt, p.ground, p.callsign
FROM generate_series(timestamptz '2026-10-29 08:00Z', '2026-10-29 08:28:30Z', interval '90 seconds') t
CROSS JOIN LATERAL (VALUES
  ('f00001', 50.0, 10.0, 11000::real, false, 'DLH1', t <= '2026-10-29 08:10Z'),
  ('f00002', 48.11, 16.57, CASE WHEN t < '2026-10-29 08:07:30Z' THEN 800 END, t >= '2026-10-29 08:07:30Z', 'AUA2',
   t <= '2026-10-29 08:12Z'),
  ('f00003', 48.17, 17.21, NULL, true, NULL, true),
  ('f00004', 48.11, 16.57, CASE WHEN t >= '2026-10-29 08:21Z' THEN 1500 END, t < '2026-10-29 08:21Z', 'AUA4', true)
) AS p(icao24, lat, lon, alt, ground, callsign, keep)
WHERE p.keep;
SQL
flights_window='{"ops": {"flights_sessionizer_op": {"config": {"window_start": "2026-10-29T08:00:00+00:00", "window_end": "2026-10-29T08:30:00+00:00"}}}}'
echo "$flights_window" | dc exec -T dagster-code sh -c 'cat > /tmp/flights_window.yaml'
for _ in 1 2; do
  dc exec -T dagster-code dagster job execute -m orchestrator.definitions -j flights_sessionizer \
    -c /tmp/flights_window.yaml >/dev/null
done
dc exec -T db psql -U postgres -d airspace -v ON_ERROR_STOP=1 -q <<'SQL'
DO $$
BEGIN
  IF (SELECT array_agg((icao24, status, finalized, dep_icao, arr_icao, arrival_method)::text ORDER BY icao24)
      FROM core.flights WHERE icao24 LIKE 'f0000%') IS DISTINCT FROM ARRAY[
       '(f00001,lost,t,,,)', '(f00002,completed,t,,LOWW,on_ground)', '(f00004,lost,t,LOWW,,)'] THEN
    RAISE EXCEPTION 'unexpected flights: %', (SELECT array_agg((icao24, status, finalized, dep_icao, arr_icao,
      arrival_method)::text ORDER BY icao24) FROM core.flights WHERE icao24 LIKE 'f0000%');
  END IF;
  IF (SELECT (n_points, arrived_at, first_seen, last_seen, max_alt_m)::text FROM core.flights WHERE icao24 = 'f00002')
     IS DISTINCT FROM '(9,"2026-10-29 08:07:30+00","2026-10-29 08:00:00+00","2026-10-29 08:12:00+00",800)' THEN
    RAISE EXCEPTION 'unexpected f00002 flight: %',
      (SELECT (n_points, arrived_at, first_seen, last_seen, max_alt_m)::text FROM core.flights WHERE icao24 = 'f00002');
  END IF;
  IF (SELECT first_seen FROM core.flights WHERE icao24 = 'f00004') <> '2026-10-29 08:21Z' THEN
    RAISE EXCEPTION 'f00004 should start at its first airborne point';
  END IF;
  IF (SELECT array_agg(rows_out ORDER BY run_id) FROM ops.job_runs WHERE job = 'flights_sessionizer' AND status = 'ok')
     IS DISTINCT FROM ARRAY[3, 0] THEN
    RAISE EXCEPTION 'expected flights_sessionizer runs writing 3, then 0 flights';
  END IF;
END $$;
SQL
echo "flights_sessionizer test passed"

# flight_labels_merge (M3.4) on the sessionizer's flights of 2026-10-29. f00001 gets both estimates
# from its closest OpenSky row (the 06:00 one is too far away); f00002 keeps its observed arrival
# and gets an opensky departure; f00004 keeps its observed departure, and its NULL arrival estimate
# changes nothing. Re-running updates nothing.
dc exec -T db psql -U postgres -d airspace -q -v ON_ERROR_STOP=1 <<'SQL'
INSERT INTO raw.opensky_flights (icao24, first_seen, last_seen, est_dep_icao, est_arr_icao, batch_id)
VALUES ('f00001', '2026-10-29 06:00Z', '2026-10-29 07:00Z', 'EGLL', 'LFPG', '00000000-0000-7000-8000-0000000000f2'),
       ('f00001', '2026-10-29 07:50Z', '2026-10-29 09:30Z', 'EDDF', 'LIRF', '00000000-0000-7000-8000-0000000000f2'),
       ('f00002', '2026-10-29 08:10Z', '2026-10-29 08:20Z', 'LOWK', 'LOWG', '00000000-0000-7000-8000-0000000000f2'),
       ('f00004', '2026-10-29 08:15Z', '2026-10-29 09:00Z', 'LOWL', NULL, '00000000-0000-7000-8000-0000000000f2');
SQL
labels_window='{"ops": {"flight_labels_merge_op": {"config": {"window_start": "2026-10-29T00:00:00+00:00", "window_end": "2026-10-30T00:00:00+00:00"}}}}'
echo "$labels_window" | dc exec -T dagster-code sh -c 'cat > /tmp/labels_window.yaml'
for _ in 1 2; do
  dc exec -T dagster-code dagster job execute -m orchestrator.definitions -j flight_labels_merge \
    -c /tmp/labels_window.yaml >/dev/null
done
dc exec -T db psql -U postgres -d airspace -v ON_ERROR_STOP=1 -q <<'SQL'
DO $$
BEGIN
  IF (SELECT array_agg((icao24, dep_icao, dep_source, arr_icao, arr_source)::text ORDER BY icao24)
      FROM core.flights WHERE icao24 LIKE 'f0000%') IS DISTINCT FROM ARRAY[
       '(f00001,EDDF,opensky,LIRF,opensky)', '(f00002,LOWK,opensky,LOWW,observed)', '(f00004,LOWW,observed,,)'] THEN
    RAISE EXCEPTION 'unexpected labels: %', (SELECT array_agg((icao24, dep_icao, dep_source, arr_icao,
      arr_source)::text ORDER BY icao24) FROM core.flights WHERE icao24 LIKE 'f0000%');
  END IF;
  IF (SELECT array_agg(rows_out ORDER BY run_id) FROM ops.job_runs WHERE job = 'flight_labels_merge' AND status = 'ok')
     IS DISTINCT FROM ARRAY[2, 0] THEN
    RAISE EXCEPTION 'expected flight_labels_merge runs updating 2, then 0 flights';
  END IF;
END $$;
SQL
echo "flight_labels_merge test passed"

# routes_refresh (M3.5) on 2026-09-01..29: RTE1 flew 3 times to LOWW and once to LZIB; RTE2 once to
# LHBP and once with no estimate (left out of the share); a flight on 09-29 is outside the window.
# The stale OLD1 route is replaced; a rebuild is the same; an empty window is refused (shrink guard).
dc exec -T db psql -U postgres -d airspace -q -v ON_ERROR_STOP=1 <<'SQL'
INSERT INTO ref.callsign_routes VALUES ('OLD1', 'EDDM', 5, 1, '2026-08-01', 'opensky');
INSERT INTO raw.opensky_flights (icao24, first_seen, last_seen, callsign, est_arr_icao, batch_id)
VALUES ('r00001', '2026-09-02 10:00Z', '2026-09-02 11:00Z', 'RTE1', 'LOWW', '00000000-0000-7000-8000-0000000000f3'),
       ('r00001', '2026-09-10 10:00Z', '2026-09-10 11:00Z', 'RTE1', 'LOWW', '00000000-0000-7000-8000-0000000000f3'),
       ('r00002', '2026-09-20 23:30Z', '2026-09-21 00:30Z', 'RTE1', 'LOWW', '00000000-0000-7000-8000-0000000000f3'),
       ('r00002', '2026-09-05 10:00Z', '2026-09-05 11:00Z', 'RTE1', 'LZIB', '00000000-0000-7000-8000-0000000000f3'),
       ('r00003', '2026-09-03 10:00Z', '2026-09-03 11:00Z', 'RTE2', 'LHBP', '00000000-0000-7000-8000-0000000000f3'),
       ('r00003', '2026-09-04 10:00Z', '2026-09-04 11:00Z', 'RTE2', NULL, '00000000-0000-7000-8000-0000000000f3'),
       ('r00003', '2026-09-29 10:00Z', '2026-09-29 11:00Z', 'RTE2', 'LZIB', '00000000-0000-7000-8000-0000000000f3');
SQL
routes_window='{"ops": {"routes_refresh_op": {"config": {"window_start": "2026-09-01T00:00:00+00:00", "window_end": "2026-09-29T00:00:00+00:00"}}}}'
echo "$routes_window" | dc exec -T dagster-code sh -c 'cat > /tmp/routes_window.yaml'
for _ in 1 2; do
  dc exec -T dagster-code dagster job execute -m orchestrator.definitions -j routes_refresh \
    -c /tmp/routes_window.yaml >/dev/null
done
routes_empty='{"ops": {"routes_refresh_op": {"config": {"window_start": "2025-01-01T00:00:00+00:00", "window_end": "2025-01-29T00:00:00+00:00"}}}}'
echo "$routes_empty" | dc exec -T dagster-code sh -c 'cat > /tmp/routes_empty.yaml'
if dc exec -T dagster-code dagster job execute -m orchestrator.definitions -j routes_refresh \
    -c /tmp/routes_empty.yaml >/dev/null 2>&1; then
  echo "routes_refresh replaced the routes with an empty window" >&2
  exit 1
fi
dc exec -T db psql -U postgres -d airspace -v ON_ERROR_STOP=1 -q <<'SQL'
DO $$
BEGIN
  IF (SELECT array_agg((callsign, destination, n_flights, share, last_seen, source)::text
                       ORDER BY callsign, destination) FROM ref.callsign_routes)
     IS DISTINCT FROM ARRAY['(RTE1,LOWW,3,0.75,2026-09-20,opensky)', '(RTE1,LZIB,1,0.25,2026-09-05,opensky)',
                            '(RTE2,LHBP,1,1,2026-09-03,opensky)'] THEN
    RAISE EXCEPTION 'unexpected routes: %', (SELECT array_agg((callsign, destination, n_flights, share, last_seen,
      source)::text ORDER BY callsign, destination) FROM ref.callsign_routes);
  END IF;
  IF (SELECT array_agg((status, rows_out)::text ORDER BY run_id) FROM ops.job_runs WHERE job = 'routes_refresh')
     IS DISTINCT FROM ARRAY['(ok,3)', '(ok,3)', '(failed,)'] THEN
    RAISE EXCEPTION 'expected routes_refresh runs ok 3, ok 3, then failed';
  END IF;
END $$;
SQL
echo "routes_refresh test passed"

# destination_inference (M4.9): an active RTE1 flight gets RTE1's top two routes, and replaying the
# same tick updates the same prediction row instead of appending another one.
dc exec -T db psql -U postgres -d airspace -q -v ON_ERROR_STOP=1 <<'SQL'
INSERT INTO core.flights
  (flight_id, icao24, callsign, first_seen, last_seen, status, n_points)
VALUES
  ('0192f0c4-0000-7000-8000-0000000000d9', 'd00001', 'RTE1',
   '2026-11-26 10:00Z', '2026-11-26 11:00Z', 'active', 10);
SQL
dest_window='{"ops": {"destination_inference_op": {"config": {"window_end": "2026-11-26T12:00:00+00:00"}}}}'
echo "$dest_window" | dc exec -T dagster-code sh -c 'cat > /tmp/dest_window.yaml'
for _ in 1 2; do
  dc exec -T dagster-code dagster job execute -m orchestrator.definitions -j destination_inference \
    -c /tmp/dest_window.yaml >/dev/null
done
dc exec -T db psql -U postgres -d airspace -q -v ON_ERROR_STOP=1 <<'SQL'
DO $$
BEGIN
  IF (SELECT candidates FROM ml.dest_predictions
      WHERE flight_id = '0192f0c4-0000-7000-8000-0000000000d9')
     IS DISTINCT FROM '[{"icao":"LOWW","p":0.75},{"icao":"LZIB","p":0.25}]'::jsonb THEN
    RAISE EXCEPTION 'unexpected destination candidates: %',
      (SELECT candidates FROM ml.dest_predictions
       WHERE flight_id = '0192f0c4-0000-7000-8000-0000000000d9');
  END IF;
  IF (SELECT count(*) FROM ml.dest_predictions
      WHERE flight_id = '0192f0c4-0000-7000-8000-0000000000d9') <> 1 THEN
    RAISE EXCEPTION 'destination_inference was not idempotent';
  END IF;
  IF (SELECT count(*) FROM ops.job_runs
      WHERE job = 'destination_inference' AND status = 'ok') <> 2 THEN
    RAISE EXCEPTION 'expected two successful destination_inference runs';
  END IF;
END $$;
DELETE FROM core.flights WHERE flight_id = '0192f0c4-0000-7000-8000-0000000000d9';
SQL
echo "destination_inference test passed"

# baseline_recompute (M4.1) over a 28-day window starting on a Monday 5-6 weeks ago (recent enough
# for raw retention). Monday 10:00-11:00 (hour of week 10) has 5 snapshots per bucket in weeks 0-2
# and 2 in week 3 (an outage, left out). Cell A has densities 1, 2, 3 in weeks 0-2 except an empty
# last bucket in week 2 (a zero): median 2, MAD 1, 3 weeks; its week-3 density 10 is ignored. Cell B
# has density 2 in week 0 only, so 4 busy and 8 empty buckets: median 0, MAD 0, 1 week. The stale
# row is replaced; a rerun is the same; an empty window is refused.
base_start=$(date -u -d "$(date -u +%F) -$(( $(date -u +%u) - 1 + 35 )) days" +%F)
base_end=$(date -u -d "$base_start +28 days" +%F)
dc exec -T db psql -U postgres -d airspace -q -v ON_ERROR_STOP=1 -v start="$base_start" -v end="$base_end" <<'SQL'
INSERT INTO agg.baseline_h3_how VALUES (1, 0, 9, 9, 4, now());
CREATE TEMP TABLE snaps AS
SELECT ((:'start'::date + 7 * w) + time '10:00' + make_interval(mins => 15 * b, secs => 90 * s))
         AT TIME ZONE 'UTC' AS t, w, b
FROM generate_series(0, 3) w, generate_series(0, 3) b, generate_series(0, 4) s
WHERE w < 3 OR s < 2;
INSERT INTO ops.ingest_batches (batch_id, collector_id, query_kind, requested_at, snapshot_time, http_status)
SELECT gen_random_uuid(), 'test-01', 'states_global', t, t, 200 FROM snaps;
INSERT INTO raw.state_vectors (snapshot_time, icao24, batch_id, h3_r4, on_ground, baro_altitude_m)
SELECT s.t, c.tag || lpad(k::text, 4, '0'), '00000000-0000-7000-8000-0000000000f4', c.cell, false, 10000
FROM snaps s
CROSS JOIN LATERAL (VALUES
  ('ba', 595183493020581887, CASE s.w WHEN 0 THEN 1 WHEN 1 THEN 2 WHEN 2 THEN CASE WHEN s.b < 3 THEN 3 ELSE 0 END ELSE 10 END),
  ('bb', 595003156912406527, CASE WHEN s.w = 0 THEN 2 ELSE 0 END)
) AS c(tag, cell, d)
CROSS JOIN LATERAL generate_series(1, c.d) k;
CALL refresh_continuous_aggregate('agg.traffic_h3_15m', :'start'::date::timestamp AT TIME ZONE 'UTC',
                                  :'end'::date::timestamp AT TIME ZONE 'UTC');
SQL
base_window="{\"ops\": {\"baseline_recompute_op\": {\"config\": {\"window_start\": \"${base_start}T00:00:00+00:00\", \"window_end\": \"${base_end}T00:00:00+00:00\"}}}}"
echo "$base_window" | dc exec -T dagster-code sh -c 'cat > /tmp/base_window.yaml'
for _ in 1 2; do
  dc exec -T dagster-code dagster job execute -m orchestrator.definitions -j baseline_recompute \
    -c /tmp/base_window.yaml >/dev/null
done
base_empty='{"ops": {"baseline_recompute_op": {"config": {"window_start": "2025-01-06T00:00:00+00:00", "window_end": "2025-02-03T00:00:00+00:00"}}}}'
echo "$base_empty" | dc exec -T dagster-code sh -c 'cat > /tmp/base_empty.yaml'
if dc exec -T dagster-code dagster job execute -m orchestrator.definitions -j baseline_recompute \
    -c /tmp/base_empty.yaml >/dev/null 2>&1; then
  echo "baseline_recompute replaced the baseline with an empty window" >&2
  exit 1
fi
dc exec -T db psql -U postgres -d airspace -v ON_ERROR_STOP=1 -q <<'SQL'
DO $$
BEGIN
  IF (SELECT array_agg((h3_r4, hour_of_week, median_density, mad_density, n_weeks)::text ORDER BY h3_r4)
      FROM agg.baseline_h3_how WHERE h3_r4 IN (595183493020581887, 595003156912406527, 1))
     IS DISTINCT FROM ARRAY['(595003156912406527,10,0,0,1)', '(595183493020581887,10,2,1,3)'] THEN
    RAISE EXCEPTION 'unexpected baseline: %', (SELECT array_agg((h3_r4, hour_of_week, median_density,
      mad_density, n_weeks)::text ORDER BY h3_r4) FROM agg.baseline_h3_how
      WHERE h3_r4 IN (595183493020581887, 595003156912406527, 1));
  END IF;
  IF (SELECT array_agg(status ORDER BY run_id) FROM ops.job_runs WHERE job = 'baseline_recompute')
     IS DISTINCT FROM ARRAY['ok', 'ok', 'failed'] THEN
    RAISE EXCEPTION 'expected baseline_recompute runs ok, ok, then failed';
  END IF;
  IF (SELECT count(DISTINCT rows_out) FROM ops.job_runs WHERE job = 'baseline_recompute' AND status = 'ok') <> 1 THEN
    RAISE EXCEPTION 'a baseline_recompute rerun stored a different number of rows';
  END IF;
END $$;
SQL
echo "baseline_recompute test passed"

# dq_checks (M3.7) for 18:20-19:20 two days ago (the window holding 19:00, so flight lists are
# checked): 30 of 40 slots arrive, from the window start on, then nothing (coverage 75% and a 990 s
# gap: fail). The one snapshot with rows has 10 aircraft, 2 without a position (20%: warn) and 1 at
# 500 m/s (10%: warn), all last heard 40 s before (warn). No flight lists (fail), no credit reset
# seen (pass, no value). Three fails become dq_fail events; a rerun changes nothing.
dq_day=$(date -u -d '-2 days' +%F)
dc exec -T db psql -U postgres -d airspace -q -v ON_ERROR_STOP=1 -v day="$dq_day" <<'SQL'
CREATE TEMP TABLE dq_snaps AS
SELECT (:'day'::date + time '18:20')::timestamp AT TIME ZONE 'UTC' + i * interval '90 seconds' AS t, i
FROM generate_series(0, 29) i;
INSERT INTO ops.ingest_batches (batch_id, collector_id, query_kind, requested_at, snapshot_time, received_at,
                                http_status, n_states, credits_remaining)
SELECT ('00000000-0000-7000-8000-' || lpad(to_hex(4096 + i), 12, '0'))::uuid, 'test-01', 'states_global', t, t,
       t + interval '5 seconds', 200, 5000, 3000 - 4 * i
FROM dq_snaps;
INSERT INTO raw.state_vectors (snapshot_time, icao24, batch_id, lat, lon, velocity_ms, last_contact)
SELECT t, 'dq' || lpad(k::text, 4, '0'), '00000000-0000-7000-8000-000000001000',
       CASE WHEN k > 2 THEN 48.0 END, CASE WHEN k > 2 THEN 16.0 END,
       CASE WHEN k = 3 THEN 500 ELSE 200 END, t - interval '40 seconds'
FROM dq_snaps CROSS JOIN generate_series(1, 10) k WHERE i = 0;
SQL
dq_window="{\"ops\": {\"dq_checks_op\": {\"config\": {\"window_start\": \"${dq_day}T18:20:00+00:00\", \"window_end\": \"${dq_day}T19:20:00+00:00\"}}}}"
echo "$dq_window" | dc exec -T dagster-code sh -c 'cat > /tmp/dq_window.yaml'
for _ in 1 2; do
  dc exec -T dagster-code dagster job execute -m orchestrator.definitions -j dq_checks \
    -c /tmp/dq_window.yaml >/dev/null
done
dc exec -T db psql -U postgres -d airspace -v ON_ERROR_STOP=1 -q <<'SQL'
DO $$
BEGIN
  IF (SELECT array_agg((check_name, status)::text ORDER BY check_name) FROM ops.dq_results)
     IS DISTINCT FROM ARRAY['(aircraft_count_range,pass)', '(credits_remaining,pass)', '(flight_lists_loaded,fail)',
       '(ingest_lag,pass)', '(null_position_rate,warn)', '(physical_bounds,warn)', '(slot_coverage,fail)',
       '(snapshot_gap,fail)', '(staleness,warn)'] THEN
    RAISE EXCEPTION 'unexpected dq results: %',
      (SELECT array_agg((check_name, status, value)::text ORDER BY check_name) FROM ops.dq_results);
  END IF;
  IF (SELECT array_agg(value ORDER BY check_name) FROM ops.dq_results
      WHERE check_name IN ('null_position_rate', 'slot_coverage', 'snapshot_gap', 'staleness'))
     IS DISTINCT FROM ARRAY[0.2, 0.75, 990, 40]::double precision[] THEN
    RAISE EXCEPTION 'unexpected dq values: %', (SELECT array_agg((check_name, value)::text ORDER BY check_name)
      FROM ops.dq_results);
  END IF;
  -- Only this window's events (db/tests/test_schema.sql inserts a dq_fail row of its own).
  IF (SELECT count(*) FROM core.events WHERE kind = 'dq_fail' AND ts = (SELECT max(checked_at) FROM ops.dq_results)) <> 3 THEN
    RAISE EXCEPTION 'expected 3 dq_fail events, got %', (SELECT array_agg(dedupe_key) FROM core.events WHERE kind = 'dq_fail');
  END IF;
  IF (SELECT array_agg(rows_out ORDER BY run_id) FROM ops.job_runs WHERE job = 'dq_checks' AND status = 'ok')
     IS DISTINCT FROM ARRAY[9, 9] THEN
    RAISE EXCEPTION 'expected two dq_checks runs with 9 results';
  END IF;
END $$;
SQL
echo "dq_checks test passed"

# flights_rebuild (M3.9) over 2026-10-29 08:05-08:15, after the sessionizer test's flights were
# finalised: a late point of f00001 (08:11:30) arrives, and f00005 flew 08:06-08:09 but was never
# sessionized (a backlog). f00001 and f00002 overlap the window and are rebuilt (f00001 now ends at
# the late point; f00002 is the same flight again); f00005 gets its flight; f00004 (from 08:21)
# is untouched. A rerun gives the same flights.
dc exec -T db psql -U postgres -d airspace -q -v ON_ERROR_STOP=1 <<'SQL'
INSERT INTO raw.state_vectors (snapshot_time, icao24, batch_id, time_position, lat, lon, baro_altitude_m, on_ground, callsign)
VALUES ('2026-10-29 08:11:30Z', 'f00001', '00000000-0000-7000-8000-0000000000f1', '2026-10-29 08:11:30Z', 50.0, 10.0, 11000, false, 'DLH1');
INSERT INTO raw.state_vectors (snapshot_time, icao24, batch_id, time_position, lat, lon, baro_altitude_m, on_ground, callsign)
SELECT t, 'f00005', '00000000-0000-7000-8000-0000000000f1', t, 52.0, 13.0, 9000, false, 'EWG5'
FROM generate_series(timestamptz '2026-10-29 08:06Z', '2026-10-29 08:09Z', interval '90 seconds') t;
CREATE TABLE public.rebuild_before AS SELECT flight_id, icao24 FROM core.flights WHERE icao24 = 'f00004';
SQL
rebuild_window='{"ops": {"flights_rebuild_op": {"config": {"window_start": "2026-10-29T08:05:00+00:00", "window_end": "2026-10-29T08:15:00+00:00"}}}}'
echo "$rebuild_window" | dc exec -T dagster-code sh -c 'cat > /tmp/rebuild_window.yaml'
for _ in 1 2; do
  dc exec -T dagster-code dagster job execute -m orchestrator.definitions -j flights_rebuild \
    -c /tmp/rebuild_window.yaml >/dev/null
done
dc exec -T db psql -U postgres -d airspace -v ON_ERROR_STOP=1 -q <<'SQL'
DO $$
BEGIN
  IF (SELECT array_agg((icao24, status, finalized, arr_icao, arrival_method, n_points, last_seen)::text ORDER BY icao24)
      FROM core.flights WHERE icao24 IN ('f00001', 'f00002', 'f00005')) IS DISTINCT FROM ARRAY[
       '(f00001,lost,t,,,8,"2026-10-29 08:11:30+00")', '(f00002,completed,t,LOWW,on_ground,9,"2026-10-29 08:12:00+00")',
       '(f00005,lost,t,,,3,"2026-10-29 08:09:00+00")'] THEN
    RAISE EXCEPTION 'unexpected rebuilt flights: %', (SELECT array_agg((icao24, status, finalized, arr_icao,
      arrival_method, n_points, last_seen)::text ORDER BY icao24) FROM core.flights WHERE icao24 LIKE 'f0000%');
  END IF;
  IF (SELECT flight_id FROM core.flights WHERE icao24 = 'f00004') IS DISTINCT FROM
     (SELECT flight_id FROM public.rebuild_before) THEN
    RAISE EXCEPTION 'f00004 was rebuilt but does not overlap the window';
  END IF;
  IF (SELECT array_agg(rows_out ORDER BY run_id) FROM ops.job_runs WHERE job = 'flights_rebuild' AND status = 'ok')
     IS DISTINCT FROM ARRAY[3, 3] THEN
    RAISE EXCEPTION 'expected two flights_rebuild runs writing 3 flights: %',
      (SELECT array_agg((status, rows_out, error)::text ORDER BY run_id) FROM ops.job_runs WHERE job = 'flights_rebuild');
  END IF;
END $$;
DROP TABLE public.rebuild_before;
SQL
echo "flights_rebuild test passed"

# events_rebuild (M3.9) over 12:00-12:10 three days ago, which the stream-worker never saw (it only
# reads its live window): g00001 squawks 7700 in Europe for 4 snapshots, g00002 flies the go-around
# pattern at LOWW. One event each; a rerun adds none.
ev_day=$(date -u -d '-3 days' +%F)
dc exec -T db psql -U postgres -d airspace -q -v ON_ERROR_STOP=1 -v day="$ev_day" <<'SQL'
INSERT INTO raw.state_vectors (snapshot_time, icao24, batch_id, time_position, lat, lon,
                               baro_altitude_m, on_ground, vertical_rate_ms, squawk, callsign)
SELECT ts, a.icao24, '00000000-0000-7000-8000-0000000000c2', ts, a.lat, a.lon, a.alt, false, a.vr, a.squawk, a.callsign
FROM (VALUES
  ('g00001', 0, 47.5, 19.0, 9000, 0, '7700', 'WZZ7'), ('g00001', 1, 47.5, 19.1, 9000, 0, '7700', 'WZZ7'),
  ('g00001', 2, 47.5, 19.2, 9000, 0, '7700', 'WZZ7'), ('g00001', 3, 47.5, 19.3, 9000, 0, '7700', 'WZZ7'),
  ('g00002', 1, 48.13, 16.60, 600, -1, '1000', 'AUA479'), ('g00002', 2, 48.13, 16.60, 400, -4, '1000', 'AUA479'),
  ('g00002', 3, 48.13, 16.61, 450, 6, '1000', 'AUA479'), ('g00002', 4, 48.14, 16.62, 600, 7, '1000', 'AUA479')
) AS a(icao24, k, lat, lon, alt, vr, squawk, callsign)
CROSS JOIN LATERAL (SELECT (:'day'::date + time '12:00')::timestamp AT TIME ZONE 'UTC' + a.k * interval '60 seconds' AS ts) t;
SQL
ev_window="{\"ops\": {\"events_rebuild_op\": {\"config\": {\"window_start\": \"${ev_day}T12:00:00+00:00\", \"window_end\": \"${ev_day}T12:10:00+00:00\"}}}}"
echo "$ev_window" | dc exec -T dagster-code sh -c 'cat > /tmp/ev_window.yaml'
for _ in 1 2; do
  dc exec -T dagster-code dagster job execute -m orchestrator.definitions -j events_rebuild \
    -c /tmp/ev_window.yaml >/dev/null
done
dc exec -T db psql -U postgres -d airspace -v ON_ERROR_STOP=1 -q <<'SQL'
DO $$
BEGIN
  IF (SELECT string_agg(kind || ':' || icao24, ',' ORDER BY kind, icao24) FROM core.events WHERE icao24 LIKE 'g0000%')
     IS DISTINCT FROM 'go_around:g00002,squawk_7700:g00001' THEN
    RAISE EXCEPTION 'unexpected rebuilt events: %',
      (SELECT array_agg(dedupe_key) FROM core.events WHERE icao24 LIKE 'g0000%');
  END IF;
  IF (SELECT array_agg(rows_out ORDER BY run_id) FROM ops.job_runs WHERE job = 'events_rebuild' AND status = 'ok')
     IS DISTINCT FROM ARRAY[2, 0] THEN
    RAISE EXCEPTION 'expected events_rebuild runs adding 2, then 0 events: %',
      (SELECT array_agg((status, rows_out, error)::text ORDER BY run_id) FROM ops.job_runs WHERE job = 'events_rebuild');
  END IF;
END $$;
SQL
echo "events_rebuild test passed"

# ingest.replay (M3.9, D20): archives written by the collector's own code (db/tests/replay). Batch
# a1 is already known, as after a restore (ops kept, raw rows gone); a2 and the flight list a3 are
# not. Every row is stored, a2 and a3 get batch rows, a1's row is left as it was; a rerun adds nothing.
dc exec -T db psql -U postgres -d airspace -q -v ON_ERROR_STOP=1 <<'SQL'
INSERT INTO ops.ingest_batches (batch_id, collector_id, query_kind, requested_at, snapshot_time, http_status, n_states, n_inserted)
VALUES ('019ab4d0-0000-7000-8000-0000000000a1', 'test-01', 'states_global', '2026-11-24 05:59:59Z', '2026-11-24 06:00Z', 200, 2, 2);
SQL
for f in states flights; do
  dc exec -T ingest-api sh -c "cat > /tmp/$f.parquet" < "../db/tests/replay/$f.parquet"
done
dc exec -T ingest-api python -m ingest.replay /tmp/states.parquet /tmp/flights.parquet
replay_again=$(dc exec -T ingest-api python -m ingest.replay /tmp/states.parquet /tmp/flights.parquet | tail -1)
echo "$replay_again"
[ "$replay_again" = "total: 3 batches (0 new), 0 of 4 rows inserted, 0 rejected" ] || {
  echo "ingest.replay rerun was not a no-op" >&2; exit 1; }
dc exec -T db psql -U postgres -d airspace -v ON_ERROR_STOP=1 -q <<'SQL'
DO $$
BEGIN
  IF (SELECT array_agg((icao24, snapshot_time, lon, h3_r4 IS NOT NULL, batch_id)::text ORDER BY snapshot_time, icao24)
      FROM raw.state_vectors WHERE icao24 LIKE 'd0000%') IS DISTINCT FROM ARRAY[
       '(d00001,"2026-11-24 06:00:00+00",16.5,t,019ab4d0-0000-7000-8000-0000000000a1)',
       '(d00002,"2026-11-24 06:00:00+00",17,t,019ab4d0-0000-7000-8000-0000000000a1)',
       '(d00001,"2026-11-24 06:01:30+00",16.6,t,019ab4d0-0000-7000-8000-0000000000a2)'] THEN
    RAISE EXCEPTION 'unexpected replayed states: %', (SELECT array_agg((icao24, snapshot_time, lon)::text)
      FROM raw.state_vectors WHERE icao24 LIKE 'd0000%');
  END IF;
  IF (SELECT (est_dep_icao, est_arr_icao, callsign)::text FROM raw.opensky_flights WHERE icao24 = 'd00001')
     IS DISTINCT FROM '(LOWW,EDDF,RPL1)' THEN
    RAISE EXCEPTION 'replayed flight list row missing';
  END IF;
  IF (SELECT array_agg((query_kind, snapshot_time, window_start, n_states, n_inserted)::text ORDER BY batch_id)
      FROM ops.ingest_batches WHERE batch_id::text LIKE '019ab4d0-%') IS DISTINCT FROM ARRAY[
       '(states_global,"2026-11-24 06:00:00+00",,2,2)', '(states_global,"2026-11-24 06:01:30+00",,1,1)',
       '(flights_all,,"2026-11-23 00:00:00+00",1,1)'] THEN
    RAISE EXCEPTION 'unexpected replayed batches: %', (SELECT array_agg((batch_id, query_kind, n_states,
      n_inserted)::text ORDER BY batch_id) FROM ops.ingest_batches WHERE batch_id::text LIKE '019ab4d0-%');
  END IF;
END $$;
SQL
echo "ingest.replay test passed"

# Job emissions (MK.5): the runs above were measured. The events_rebuild runs (seconds ago) see the
# carbon reading the carbon_readings_record test stored, so they also get an intensity and gCO2e.
dc exec -T db psql -U postgres -d airspace -v ON_ERROR_STOP=1 -q <<'SQL'
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM ops.job_runs WHERE job IN ('dq_checks', 'events_rebuild', 'flights_rebuild')
             AND (energy_kwh IS NULL OR energy_kwh <= 0)) THEN
    RAISE EXCEPTION 'job runs without an energy estimate: %', (SELECT array_agg((job, energy_kwh)::text)
      FROM ops.job_runs WHERE job IN ('dq_checks', 'events_rebuild', 'flights_rebuild'));
  END IF;
  IF EXISTS (SELECT 1 FROM ops.job_runs WHERE job = 'events_rebuild'
             AND (intensity_g_kwh IS NULL OR abs(gco2e - energy_kwh * intensity_g_kwh) > 1e-6 * gco2e)) THEN
    RAISE EXCEPTION 'events_rebuild runs without gCO2e: %', (SELECT array_agg((energy_kwh, intensity_g_kwh, gco2e)::text)
      FROM ops.job_runs WHERE job = 'events_rebuild');
  END IF;
END $$;
SQL
echo "job emissions test passed"

# metar_backfill (M3.6) for 2026-10-01 against a stand-in for the IEM archive (a static CSV served
# by the metar_fetch test's server; the query is ignored). Target stations inside the window are
# stored with METAR prefixes and SI fields; LOWW 00:50 was already stored live and is kept; EDDM
# (not a target), a missing report and the next day are dropped; a rerun writes nothing.
dc exec -T dagster-code sh -c 'cat > /tmp/metar/iem.csv' <<'CSV'
station,valid,metar
LOWW,2026-10-01 00:20,LOWW 010020Z 15009KT CAVOK 15/07 Q1026 NOSIG
LOWW,2026-10-01 00:50,LOWW 010050Z 15009KT CAVOK 15/07 Q1026 NOSIG
LHBP,2026-10-01 05:00,LHBP 010500Z VRB02KT 0300 FG VV001 M01/M01 Q1030=
EDDM,2026-10-01 05:20,EDDM 010520Z 10007KT 9999 BKN030 02/M04 Q1018
LZIB,2026-10-01 06:00,null
LZIB,2026-10-02 00:00,LZIB 020000Z 02005KT CAVOK 12/07 Q1027 NOSIG
CSV
dc exec -T db psql -U postgres -d airspace -q -v ON_ERROR_STOP=1 <<'SQL'
INSERT INTO core.metar (station, observed_at, raw_text) VALUES ('LOWW', '2026-10-01 00:50Z', 'METAR LOWW 010050Z LIVE');
SQL
# Make sure the stand-in server is still up (a second one just fails to bind).
dc exec -d dagster-code python -m http.server 8765 --bind 127.0.0.1 --directory /tmp/metar
backfill_window='{"ops": {"metar_backfill_op": {"config": {"window_start": "2026-10-01T00:00:00+00:00", "window_end": "2026-10-02T00:00:00+00:00"}}}}'
echo "$backfill_window" | dc exec -T dagster-code sh -c 'cat > /tmp/backfill_window.yaml'
for _ in 1 2; do
  dc exec -T -e METAR_BACKFILL_URL=http://127.0.0.1:8765/iem.csv dagster-code \
    dagster job execute -m orchestrator.definitions -j metar_backfill -c /tmp/backfill_window.yaml >/dev/null
done
dc exec -T db psql -U postgres -d airspace -v ON_ERROR_STOP=1 -q <<'SQL'
DO $$
BEGIN
  IF (SELECT array_agg((station, observed_at, raw_text, wind_dir_deg, wind_speed_ms, visibility_m, ceiling_m,
                        temp_c, qnh_hpa, flight_category)::text ORDER BY observed_at)
      FROM core.metar WHERE observed_at >= '2026-10-01' AND observed_at < '2026-10-03') IS DISTINCT FROM ARRAY[
       '(LOWW,"2026-10-01 00:20:00+00","METAR LOWW 010020Z 15009KT CAVOK 15/07 Q1026 NOSIG",150,4.63,10000,,15,1026,VFR)',
       '(LOWW,"2026-10-01 00:50:00+00","METAR LOWW 010050Z LIVE",,,,,,,)',
       '(LHBP,"2026-10-01 05:00:00+00","METAR LHBP 010500Z VRB02KT 0300 FG VV001 M01/M01 Q1030",,1.03,300,30,-1,1030,LIFR)'] THEN
    RAISE EXCEPTION 'unexpected backfilled METARs: %', (SELECT array_agg((station, observed_at, raw_text)::text
      ORDER BY observed_at) FROM core.metar WHERE observed_at >= '2026-10-01' AND observed_at < '2026-10-03');
  END IF;
  IF (SELECT array_agg(rows_out ORDER BY run_id) FROM ops.job_runs WHERE job = 'metar_backfill' AND status = 'ok')
     IS DISTINCT FROM ARRAY[2, 0] THEN
    RAISE EXCEPTION 'expected metar_backfill runs writing 2, then 0 reports: %',
      (SELECT array_agg((status, rows_out, error)::text ORDER BY run_id) FROM ops.job_runs WHERE job = 'metar_backfill');
  END IF;
END $$;
SQL
echo "metar_backfill test passed"

# Fixture database (M1.17, D21): load db/seeds/fixture into a fresh, migrated database the way
# infra/dev.sh does, then check what the local stack would show.
dc exec -T db psql -U postgres -q -v ON_ERROR_STOP=1 -c "CREATE DATABASE fixture_check OWNER airspace_owner"
dc exec -T db psql -U postgres -d fixture_check -q -v ON_ERROR_STOP=1 \
  -c "CREATE EXTENSION IF NOT EXISTS timescaledb" -c "CREATE EXTENSION IF NOT EXISTS postgis"
dc run --rm -e DATABASE_URL="postgres://airspace_owner:test@db:5432/fixture_check?sslmode=disable" migrate >/dev/null
dc exec -T db psql -U postgres -d fixture_check -q -v ON_ERROR_STOP=1 -f - < ../db/seeds/fixture/fixture.sql
dc exec -T db psql -U postgres -d fixture_check -v ON_ERROR_STOP=1 -q <<'SQL'
DO $$
BEGIN
  IF (SELECT (count(*), count(DISTINCT snapshot_time))::text FROM raw.state_vectors) <> '(8881,80)' THEN
    RAISE EXCEPTION 'unexpected fixture state vectors';
  END IF;
  IF (SELECT max(snapshot_time) FROM ops.ingest_batches) < now() - interval '5 minutes' THEN
    RAISE EXCEPTION 'the fixture should end at load time';
  END IF;
  IF (SELECT count(*) FROM core.flights WHERE arr_source = 'observed') < 20
     OR (SELECT string_agg(kind, ',' ORDER BY kind) FROM core.events) <> 'go_around,squawk_7700'
     OR (SELECT count(*) FROM core.metar) <> 15 OR (SELECT count(*) FROM agg.traffic_h3_15m) = 0 THEN
    RAISE EXCEPTION 'fixture flights, events, METARs or aggregate missing';
  END IF;
END $$;
-- What public-api reads, as its role.
SET ROLE app_reader;
SELECT count(*) FROM raw.state_vectors WHERE snapshot_time = (SELECT max(snapshot_time) FROM ops.v_ingest_batches);
RESET ROLE;
SQL
echo "fixture database test passed"

# Backup and restore drill (after the aggregates test, so agg.traffic_h3_15m has data): dump without
# raw chunk data or continuous-aggregate data (D13), restore into a new database, compare, then
# check that the aggregate is rebuilt once raw data is back.
dc exec -T dagster-code dagster job execute -m orchestrator.definitions -j backup
dc exec -T dagster-code sh -c 'cat /tmp/r2/airspace-backup/*/airspace.dump'   | dc exec -T db sh -c 'cat > /tmp/airspace.dump'
dc exec -T db sh -c 'psql -U postgres -q -v ON_ERROR_STOP=1 -c "CREATE DATABASE restore_drill"   && psql -U postgres -d restore_drill -q -v ON_ERROR_STOP=1        -c "CREATE EXTENSION IF NOT EXISTS timescaledb" -c "SELECT timescaledb_pre_restore()" >/dev/null   && pg_restore -U postgres -d restore_drill --no-owner /tmp/airspace.dump   && psql -U postgres -d restore_drill -q -c "SELECT timescaledb_post_restore()" >/dev/null'
dc exec -T db psql -U postgres -d restore_drill -v ON_ERROR_STOP=1 -q <<'SQL'
DO $$
BEGIN
  IF (SELECT count(*) FROM raw.state_vectors) <> 0 THEN
    RAISE EXCEPTION 'raw chunk data was not excluded from the backup';
  END IF;
  IF (SELECT count(*) FROM agg.traffic_h3_15m) <> 0 THEN
    RAISE EXCEPTION 'continuous-aggregate data was not excluded from the backup';
  END IF;
  IF (SELECT count(*) FROM ops.collectors) < 2 OR (SELECT count(*) FROM ops.ingest_batches) = 0 THEN
    RAISE EXCEPTION 'restored backup lost ops data';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM timescaledb_information.hypertables
                 WHERE hypertable_schema = 'raw' AND hypertable_name = 'state_vectors') THEN
    RAISE EXCEPTION 'raw.state_vectors is not a hypertable after restore';
  END IF;
END $$;
-- What a replay from the archives does: raw rows come back, then the aggregate is refreshed.
INSERT INTO raw.state_vectors (snapshot_time, icao24, batch_id, h3_r4, on_ground, baro_altitude_m, vertical_rate_ms)
VALUES ('2026-10-29 10:00Z', 'a00001', '00000000-0000-7000-8000-0000000000b1', 595183493020581887, false, 10000, -5);
CALL refresh_continuous_aggregate('agg.traffic_h3_15m', '2026-10-29', '2026-10-30');
DO $$
BEGIN
  IF (SELECT n_obs FROM agg.traffic_h3_15m WHERE bucket = '2026-10-29 10:00Z') IS DISTINCT FROM 1 THEN
    RAISE EXCEPTION 'agg.traffic_h3_15m was not rebuilt from restored raw data';
  END IF;
END $$;
SQL
echo "backup and restore drill passed"

# Grafana (M1.13): every panel query runs as grafana_reader, the provisioned datasource connects
# and the ops dashboard is loaded.
python3 ../infra/grafana/check_queries.py ../infra/grafana/dashboards/*.json \
  | dc exec -T db psql -U grafana_reader -d airspace -v ON_ERROR_STOP=1 -q >/dev/null
dc up -d --wait grafana
dc exec -T grafana wget -q -O - http://admin:test@127.0.0.1:3000/api/datasources/uid/airspace/health \
  | grep -q '"status":"OK"' || { echo "grafana datasource is not healthy"; exit 1; }
dc exec -T grafana wget -q -O - "http://admin:test@127.0.0.1:3000/api/search?query=Airspace%20ops" \
  | grep -q '"uid":"airspace-ops"' || { echo "ops dashboard not provisioned"; exit 1; }
dc exec -T grafana wget -q -O - "http://admin:test@127.0.0.1:3000/api/search?query=Airspace%20sustainability" \
  | grep -q '"uid":"airspace-sustainability"' || { echo "sustainability dashboard not provisioned"; exit 1; }
echo "grafana test passed"
