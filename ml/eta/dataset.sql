-- ETA training-row extractor (docs/06-ml.md#2--arrival-time-eta). Run as a read-only role:
--   psql "$DATABASE_URL" -f ml/eta/dataset.sql > eta_rows.csv
--
-- One row per snapshot of an observed-arrival flight while it was an inbound candidate for its
-- arrival airport. `recent_vertical_rates`-style eligibility is evaluated over the previous three
-- observations. Weather context is included; the runway wind component can be derived by joining
-- `ref.runways` to the included METAR fields.
COPY (
WITH labelled AS (
  SELECT f.flight_id, f.icao24, f.arr_icao, f.arrived_at, f.first_seen,
         a.lat AS airport_lat, a.lon AS airport_lon, a.elevation_m, a.geom,
         ac.typecode
  FROM core.flights f
  JOIN ref.airports a ON a.icao = f.arr_icao
  LEFT JOIN ref.aircraft ac ON ac.icao24 = f.icao24
  WHERE f.arr_source = 'observed'
    AND f.arrived_at IS NOT NULL
    AND f.arr_icao IS NOT NULL
),
points AS (
  SELECT s.icao24, s.snapshot_time, s.lat, s.lon, s.baro_altitude_m, s.geo_altitude_m,
         s.velocity_ms, s.true_track_deg, s.vertical_rate_ms, s.on_ground,
         f.flight_id, f.arr_icao, f.arrived_at, f.first_seen, f.airport_lat,
         f.airport_lon, f.elevation_m, f.typecode,
         ST_Distance(f.geom, ST_SetSRID(ST_MakePoint(s.lon, s.lat), 4326)::geography)
           / 1000.0 AS distance_km,
         degrees(atan2(
           sin(radians(f.airport_lon - s.lon)) * cos(radians(f.airport_lat)),
           cos(radians(s.lat)) * sin(radians(f.airport_lat)) -
             sin(radians(s.lat)) * cos(radians(f.airport_lat)) *
             cos(radians(f.airport_lon - s.lon))
         )) AS bearing_deg,
         bool_or(s.vertical_rate_ms <= -2) OVER (
           PARTITION BY f.flight_id ORDER BY s.snapshot_time
           ROWS BETWEEN 2 PRECEDING AND CURRENT ROW
         ) AS descending_recent
  FROM raw.state_vectors s
  JOIN labelled f ON f.icao24 = s.icao24
    AND s.snapshot_time BETWEEN f.first_seen AND f.arrived_at
  WHERE s.lat IS NOT NULL AND s.lon IS NOT NULL
),
enriched AS (
  SELECT p.*,
         m.qnh_hpa, m.wind_dir_deg, m.wind_speed_ms, m.gust_ms, m.visibility_m,
         m.ceiling_m, m.flight_category,
         (SELECT count(*) FROM core.flights other
          WHERE other.arr_icao = p.arr_icao
            AND other.arrived_at BETWEEN p.snapshot_time - interval '30 minutes'
                                     AND p.snapshot_time) AS arrivals_30m,
         (SELECT count(*) FROM raw.state_vectors other
          WHERE other.snapshot_time = p.snapshot_time
            AND other.icao24 <> p.icao24
            AND other.lat IS NOT NULL AND other.lon IS NOT NULL
            AND ST_DWithin(
              ST_SetSRID(ST_MakePoint(other.lon, other.lat), 4326)::geography,
              ST_SetSRID(ST_MakePoint(p.lon, p.lat), 4326)::geography,
              50000
            )) AS aircraft_50km
  FROM points p
  LEFT JOIN LATERAL (
    SELECT qnh_hpa, wind_dir_deg, wind_speed_ms, gust_ms, visibility_m, ceiling_m,
           flight_category
    FROM core.metar
    WHERE station = p.arr_icao
      AND observed_at <= p.snapshot_time
      AND observed_at > p.snapshot_time - interval '90 minutes'
    ORDER BY observed_at DESC
    LIMIT 1
  ) m ON true
)
SELECT flight_id, airport_icao, snapshot_time, arrived_at,
       extract(epoch FROM (arrived_at - snapshot_time))::integer AS target_seconds,
       distance_km, velocity_ms AS ground_speed_ms, baro_altitude_m, geo_altitude_m,
       height_above_airport_m,
       vertical_rate_ms,
       true_track_deg, bearing_deg,
       ((true_track_deg - bearing_deg + 540)::numeric % 360) - 180 AS track_diff_deg,
       extract(hour FROM snapshot_time AT TIME ZONE 'UTC') AS hour_of_day,
       extract(isodow FROM snapshot_time AT TIME ZONE 'UTC') AS day_of_week,
       arrivals_30m, aircraft_50km, qnh_hpa, wind_dir_deg, wind_speed_ms, gust_ms,
       visibility_m, ceiling_m, flight_category, typecode
FROM (
  SELECT e.*,
         CASE
           WHEN e.baro_altitude_m IS NOT NULL AND e.qnh_hpa IS NOT NULL
             THEN e.baro_altitude_m + 8.3 * (e.qnh_hpa - 1013.25) - e.elevation_m
           WHEN e.baro_altitude_m IS NOT NULL
             THEN e.baro_altitude_m - e.elevation_m
           WHEN e.geo_altitude_m IS NOT NULL
             THEN e.geo_altitude_m - e.elevation_m
         END AS height_above_airport_m,
         e.arr_icao AS airport_icao
  FROM enriched e
  WHERE NOT e.on_ground
    AND e.distance_km <= 400
    AND e.true_track_deg IS NOT NULL
    AND abs(((e.true_track_deg - e.bearing_deg + 540)::numeric % 360) - 180) <= 30
    AND (e.descending_recent OR (e.baro_altitude_m IS NOT NULL AND e.baro_altitude_m <= 7000))
) candidate
ORDER BY flight_id, snapshot_time
) TO STDOUT WITH CSV HEADER;
