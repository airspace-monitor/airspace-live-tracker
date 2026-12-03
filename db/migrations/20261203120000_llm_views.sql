-- migrate:up
-- M5.3: curated read-only views in schema `llm` for text-to-SQL chat (docs/03-data-model.md,
-- docs/07-llm.md). `llm_readonly` may only SELECT from these six views; every view runs with the
-- owner's privileges (`airspace_owner`), so `llm_readonly` never needs grants on raw/core/ref/agg.

-- agg.traffic_h3_15m is owned by `jobs` (M1.10); grant SELECT to airspace_owner so the owner of
-- llm.v_traffic_hourly can read it on behalf of callers.
SET ROLE jobs;
GRANT SELECT ON agg.traffic_h3_15m TO airspace_owner;
RESET ROLE;

-- 1. Latest live global snapshot (within the 10-minute live window, Q12) enriched with aircraft,
-- airline and country overflown. Scalar max() preserves TimescaleDB runtime chunk exclusion.
CREATE OR REPLACE VIEW llm.v_live_aircraft AS
SELECT s.snapshot_time,
       s.icao24,
       s.callsign,
       s.lon,
       s.lat,
       s.baro_altitude_m,
       s.velocity_ms,
       s.true_track_deg,
       s.vertical_rate_ms,
       s.on_ground,
       s.squawk,
       a.registration,
       a.typecode,
       a.operator,
       al.name AS airline_name,
       hc.iso_a2 AS over_country_iso,
       co.name AS over_country
FROM raw.state_vectors s
LEFT JOIN ref.aircraft a ON a.icao24 = s.icao24
LEFT JOIN ref.airlines al ON al.icao = upper(left(s.callsign, 3))
LEFT JOIN ref.h3_r4_country hc ON hc.h3_r4 = s.h3_r4
LEFT JOIN ref.countries co ON co.iso_a2 = hc.iso_a2
WHERE s.snapshot_time = (
  SELECT max(snapshot_time)
  FROM raw.state_vectors
  WHERE snapshot_time >= now() - interval '10 minutes'
)
  AND s.lat IS NOT NULL
  AND s.lon IS NOT NULL;

-- 2. Flights from the last 30 days enriched with airport and airline names.
CREATE OR REPLACE VIEW llm.v_flights AS
SELECT f.flight_id,
       f.icao24,
       f.callsign,
       al.name AS airline_name,
       ac.typecode,
       ac.registration,
       f.first_seen,
       f.last_seen,
       f.dep_icao,
       dep.name AS dep_airport,
       dep.country AS dep_country,
       f.arr_icao,
       arr.name AS arr_airport,
       arr.country AS arr_country,
       f.arrived_at,
       f.status,
       f.finalized,
       f.max_alt_m
FROM core.flights f
LEFT JOIN ref.airlines al ON al.icao = upper(left(f.callsign, 3))
LEFT JOIN ref.aircraft ac ON ac.icao24 = f.icao24
LEFT JOIN ref.airports dep ON dep.icao = f.dep_icao
LEFT JOIN ref.airports arr ON arr.icao = f.arr_icao
WHERE f.first_seen >= now() - interval '30 days';

-- 3. Hourly average airborne aircraft per H3 r4 cell and country (last 30 days, healthy buckets).
CREATE OR REPLACE VIEW llm.v_traffic_hourly AS
SELECT date_trunc('hour', t.bucket AT TIME ZONE 'UTC') AT TIME ZONE 'UTC' AS hour,
       t.h3_r4,
       hc.iso_a2 AS country_iso,
       co.name AS country_name,
       avg(t.n_obs::double precision / c.n_global_snapshots) AS avg_aircraft,
       avg(t.avg_alt_m) AS avg_alt_m,
       avg(t.n_descending::double precision / nullif(t.n_obs, 0)) AS share_descending
FROM agg.traffic_h3_15m t
JOIN agg.coverage_15m c ON c.bucket = t.bucket
LEFT JOIN ref.h3_r4_country hc ON hc.h3_r4 = t.h3_r4
LEFT JOIN ref.countries co ON co.iso_a2 = hc.iso_a2
WHERE t.bucket >= now() - interval '30 days'
  AND c.bucket >= now() - interval '30 days'
  AND c.n_global_snapshots >= 5
GROUP BY 1, 2, 3, 4;

-- 4. Curated airspace events (squawks, go-arounds, anomalies, gaps, DQ failures).
CREATE OR REPLACE VIEW llm.v_events AS
SELECT event_id,
       ts,
       kind,
       severity,
       icao24,
       callsign,
       airport_icao,
       lon,
       lat,
       title,
       payload
FROM core.events;

-- 5. Latest ETA prediction per active inbound flight (last 10 minutes).
CREATE OR REPLACE VIEW llm.v_arrivals AS
WITH latest AS (
  SELECT DISTINCT ON (p.flight_id)
         p.flight_id, p.icao24, p.airport_icao, p.predicted_at,
         p.eta_p10, p.eta_p50, p.eta_p90, p.distance_km, p.model_version
  FROM ml.eta_predictions p
  WHERE p.predicted_at >= now() - interval '10 minutes'
  ORDER BY p.flight_id, p.predicted_at DESC
)
SELECT l.flight_id,
       l.icao24,
       f.callsign,
       al.name AS airline_name,
       f.dep_icao,
       l.airport_icao,
       a.name AS airport_name,
       l.predicted_at,
       l.eta_p10,
       l.eta_p50,
       l.eta_p90,
       l.distance_km,
       l.model_version
FROM latest l
JOIN core.flights f ON f.flight_id = l.flight_id
LEFT JOIN ref.airlines al ON al.icao = upper(left(f.callsign, 3))
LEFT JOIN ref.airports a ON a.icao = l.airport_icao
WHERE f.arrived_at IS NULL;

-- 6. Latest METAR weather report per station (SI units).
CREATE OR REPLACE VIEW llm.v_weather AS
SELECT DISTINCT ON (m.station)
       m.station,
       a.name AS airport_name,
       m.observed_at,
       m.raw_text,
       m.wind_dir_deg,
       m.wind_speed_ms,
       m.gust_ms,
       m.visibility_m,
       m.ceiling_m,
       m.temp_c,
       m.dewpoint_c,
       m.qnh_hpa,
       m.flight_category
FROM core.metar m
LEFT JOIN ref.airports a ON a.icao = m.station
ORDER BY m.station, m.observed_at DESC;

GRANT SELECT ON
  llm.v_live_aircraft,
  llm.v_flights,
  llm.v_traffic_hourly,
  llm.v_events,
  llm.v_arrivals,
  llm.v_weather
TO llm_readonly, app_reader, jobs;

-- migrate:down
