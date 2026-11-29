-- Destination evaluation rows (docs/06-ml.md#3--destination, M4.10).
--   psql "$DATABASE_URL" -f ml/destination/evaluation.sql > destination_eval.csv
--
-- One row per finalized labelled flight at 10%, 50% and 90% of its observed duration, with the
-- latest route-lookup candidates at or before that point and the aircraft position/track for the
-- nearest-airport baseline.
COPY (
WITH labelled AS (
  SELECT f.flight_id, f.icao24, f.arr_icao, f.arr_source, f.first_seen, f.last_seen
  FROM core.flights f
  WHERE f.arr_icao IS NOT NULL
    AND f.arr_source IN ('observed', 'opensky')
    AND f.finalized
),
fractions(fraction) AS (
  VALUES (0.1::double precision), (0.5::double precision), (0.9::double precision)
),
at_progress AS (
  SELECT l.*, f.fraction,
         l.first_seen + (l.last_seen - l.first_seen) * f.fraction AS at
  FROM labelled l CROSS JOIN fractions f
)
SELECT p.flight_id, p.icao24, p.arr_icao, p.arr_source, p.first_seen, p.last_seen,
       p.fraction, p.at,
       s.lon, s.lat, s.true_track_deg,
       d.candidates
FROM at_progress p
LEFT JOIN LATERAL (
  SELECT lon, lat, true_track_deg
  FROM raw.state_vectors
  WHERE icao24 = p.icao24 AND snapshot_time <= p.at
  ORDER BY snapshot_time DESC
  LIMIT 1
) s ON true
LEFT JOIN LATERAL (
  SELECT candidates
  FROM ml.dest_predictions
  WHERE flight_id = p.flight_id AND predicted_at <= p.at
  ORDER BY predicted_at DESC
  LIMIT 1
) d ON true
ORDER BY p.flight_id, p.fraction
) TO STDOUT WITH CSV HEADER;
