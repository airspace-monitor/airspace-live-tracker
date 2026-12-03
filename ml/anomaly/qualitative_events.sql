-- Inspect real anomaly events for qualitative review in ml/anomaly/MODEL_CARD.md (M4.4).
--
-- Lists anomaly_start / anomaly_end events with their region (country from ref.h3_r4_country),
-- severity/direction/cell count/z-score, and concurrent flight categories at the three target
-- airports (LOWW, LZIB, LHBP) to help separate real weather/airspace events from receiver outages.
--
--   psql "$DATABASE_URL" \
--     -v window_start=2026-11-25T00:00:00Z \
--     -v window_end=2026-12-03T00:00:00Z \
--     -f ml/anomaly/qualitative_events.sql > /tmp/anomaly_events.csv
COPY (
SELECT e.event_id,
       e.ts,
       e.kind,
       e.payload->>'direction' AS direction,
       (e.payload->>'cells')::int AS cluster_cells,
       (e.payload->>'z')::double precision AS anchor_z,
       to_hex(e.h3_r4) AS anchor_h3,
       round(e.lat::numeric, 3) AS lat,
       round(e.lon::numeric, 3) AS lon,
       c.iso_a2 AS country_code,
       co.name AS country_name,
       e.title,
       (
         SELECT string_agg(
           m.station || ':' || coalesce(m.flight_category, '?')
           || '(' || coalesce(round(m.wind_speed_ms::numeric, 1)::text, '?') || 'm/s)',
           ' '
           ORDER BY m.station
         )
         FROM (
           SELECT DISTINCT ON (station) station, flight_category, wind_speed_ms
           FROM core.metar
           WHERE observed_at <= e.ts
             AND observed_at > e.ts - interval '90 minutes'
           ORDER BY station, observed_at DESC
         ) m
       ) AS target_metar
FROM core.events e
LEFT JOIN ref.h3_r4_country c ON c.h3_r4 = e.h3_r4
LEFT JOIN ref.countries co ON co.iso_a2 = c.iso_a2
WHERE e.kind IN ('anomaly_start', 'anomaly_end')
  AND e.ts >= :'window_start'::timestamptz
  AND e.ts < :'window_end'::timestamptz
ORDER BY e.ts DESC, abs(coalesce((e.payload->>'z')::double precision, 0)) DESC
) TO STDOUT WITH CSV HEADER;
