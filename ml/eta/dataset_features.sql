-- WARNING: this is the older 28-day, one-statement extractor. Do NOT run it as-is on the
-- production primary: it has no constant raw.state_vectors bound and caused a PostgreSQL OOM
-- crash recovery on 2026-11-30. Use extract_range.sh / extract_day.sql for a bounded per-day
-- extraction.
--
-- Safe M4.7 ETA feature extractor: kinematics, weather and aircraft type only.
--
-- It deliberately omits the expensive `aircraft_50km` and `arrivals_30m` correlated counts that
-- made the full dataset.sql unsuitable for the production database. Add those later as a separate
-- batch feature, not inside this per-snapshot query.
--
--   psql "$DATABASE_URL" -f ml/eta/dataset_features.sql > /tmp/eta_features.csv
--
-- The output is one row per inbound-candidate snapshot with an observed touchdown label.
COPY (
WITH labelled AS (
  SELECT f.flight_id, f.icao24, f.arr_icao, f.arrived_at, f.first_seen,
         a.lat AS airport_lat, a.lon AS airport_lon, a.elevation_m, a.geom,
         ac.typecode
  FROM core.flights f
  JOIN ref.airports a ON a.icao = f.arr_icao
  LEFT JOIN ref.aircraft ac ON ac.icao24 = f.icao24
  WHERE f.arr_source = 'observed'
    AND f.arrived_at >= now() - interval '28 days'
    AND f.arrived_at IS NOT NULL
    AND f.arr_icao IS NOT NULL
),
points AS (
  SELECT f.flight_id, f.icao24, f.arr_icao, f.arrived_at, f.first_seen,
         s.snapshot_time, s.baro_altitude_m, s.geo_altitude_m,
         s.velocity_ms, s.true_track_deg, s.vertical_rate_ms, s.on_ground,
         ST_Distance(
           f.geom,
           ST_SetSRID(ST_MakePoint(s.lon, s.lat), 4326)::geography
         ) / 1000.0 AS distance_km,
         degrees(atan2(
           sin(radians(f.airport_lon - s.lon)) * cos(radians(f.airport_lat)),
           cos(radians(s.lat)) * sin(radians(f.airport_lat)) -
             sin(radians(s.lat)) * cos(radians(f.airport_lat)) *
             cos(radians(f.airport_lon - s.lon))
         )) AS bearing_deg,
         bool_or(s.vertical_rate_ms <= -2) OVER (
           PARTITION BY f.flight_id
           ORDER BY s.snapshot_time
           ROWS BETWEEN 2 PRECEDING AND CURRENT ROW
         ) AS descending_recent,
         f.elevation_m, f.typecode
  FROM raw.state_vectors s
  JOIN labelled f
    ON f.icao24 = s.icao24
   AND s.snapshot_time BETWEEN f.first_seen AND f.arrived_at
  WHERE s.lat IS NOT NULL AND s.lon IS NOT NULL
),
enriched AS (
  SELECT p.*,
         m.qnh_hpa, m.wind_dir_deg, m.wind_speed_ms, m.visibility_m, m.ceiling_m,
         m.flight_category
  FROM points p
  LEFT JOIN LATERAL (
    SELECT qnh_hpa, wind_dir_deg, wind_speed_ms, visibility_m, ceiling_m, flight_category
    FROM core.metar
    WHERE station = p.arr_icao
      AND observed_at <= p.snapshot_time
      AND observed_at > p.snapshot_time - interval '90 minutes'
    ORDER BY observed_at DESC
    LIMIT 1
  ) m ON true
)
SELECT flight_id, arr_icao AS airport_icao, snapshot_time, arrived_at,
       extract(epoch FROM (arrived_at - snapshot_time))::integer AS target_seconds,
       distance_km, velocity_ms AS ground_speed_ms,
       baro_altitude_m, geo_altitude_m,
       CASE
         WHEN baro_altitude_m IS NOT NULL AND qnh_hpa IS NOT NULL
           THEN baro_altitude_m + 8.3 * (qnh_hpa - 1013.25) - elevation_m
         WHEN baro_altitude_m IS NOT NULL THEN baro_altitude_m - elevation_m
         WHEN geo_altitude_m IS NOT NULL THEN geo_altitude_m - elevation_m
       END AS height_above_airport_m,
       vertical_rate_ms,
       ((true_track_deg - bearing_deg + 540)::numeric % 360) - 180 AS track_diff_deg,
       extract(hour FROM snapshot_time AT TIME ZONE 'UTC') AS hour_of_day,
       extract(isodow FROM snapshot_time AT TIME ZONE 'UTC') AS day_of_week,
       wind_dir_deg, wind_speed_ms, visibility_m, ceiling_m, flight_category, typecode
FROM enriched
WHERE NOT on_ground
  AND distance_km <= 400
  AND true_track_deg IS NOT NULL
  AND abs(((true_track_deg - bearing_deg + 540)::numeric % 360) - 180) <= 30
  AND (descending_recent OR (baro_altitude_m IS NOT NULL AND baro_altitude_m <= 7000))
ORDER BY flight_id, snapshot_time
) TO STDOUT WITH CSV HEADER;
