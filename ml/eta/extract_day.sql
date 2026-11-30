-- One-day ETA extraction. Run with psql variables:
--
--   psql "$DATABASE_URL" \
--     -v day_start=2026-11-25 -v day_end=2026-11-26 \
--     -f ml/eta/extract_day.sql
--
-- The raw.state_vectors bounds are constants, so TimescaleDB can skip chunks. The six-hour
-- margin keeps flights that took off before the day but arrived during it.
COPY (
WITH labelled AS (
  SELECT f.flight_id, f.icao24, f.arr_icao, f.arrived_at, f.first_seen,
         a.lat AS airport_lat, a.lon AS airport_lon, a.elevation_m, a.geom,
         ac.typecode
  FROM core.flights f
  JOIN ref.airports a ON a.icao = f.arr_icao
  LEFT JOIN ref.aircraft ac ON ac.icao24 = f.icao24
  WHERE f.arr_source = 'observed'
    AND f.arrived_at >= :'day_start'::timestamptz
    AND f.arrived_at < :'day_end'::timestamptz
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
  WHERE s.snapshot_time >= :'day_start'::timestamptz - interval '6 hours'
    AND s.snapshot_time < :'day_end'::timestamptz
    AND s.lat IS NOT NULL AND s.lon IS NOT NULL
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
