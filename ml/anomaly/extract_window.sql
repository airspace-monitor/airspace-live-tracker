-- Extract 15-minute H3 traffic densities for anomaly hold-out evaluation (M4.4).
--
-- Use a 35-day window (28 days before holdout_start for the leak-free baseline + 7 days hold-out):
--
--   psql "$DATABASE_URL" \
--     -v window_start=2026-10-29T00:00:00Z \
--     -v window_end=2026-12-03T00:00:00Z \
--     -f ml/anomaly/extract_window.sql > /tmp/anomaly_traffic.csv
COPY (
SELECT t.bucket,
       t.h3_r4,
       t.n_obs::double precision / c.n_global_snapshots AS density
FROM agg.traffic_h3_15m t
JOIN agg.coverage_15m c ON c.bucket = t.bucket
WHERE t.bucket >= :'window_start'::timestamptz
  AND t.bucket < :'window_end'::timestamptz
  AND c.bucket >= :'window_start'::timestamptz
  AND c.bucket < :'window_end'::timestamptz
  AND c.n_global_snapshots >= 5
ORDER BY t.bucket, t.h3_r4
) TO STDOUT WITH CSV HEADER;
