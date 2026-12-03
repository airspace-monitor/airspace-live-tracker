-- Extract covered 15-minute buckets for anomaly hold-out evaluation (M4.4, D18).
--
-- Every covered bucket (n_global_snapshots >= 5) is needed so cells with no row in
-- agg.traffic_h3_15m are zero-padded in the leak-free 28-day baseline and scored as
-- density = 0 during the hold-out week.
--
--   psql "$DATABASE_URL" \
--     -v window_start=2026-10-29T00:00:00Z \
--     -v window_end=2026-12-03T00:00:00Z \
--     -f ml/anomaly/extract_coverage.sql > /tmp/anomaly_coverage.csv
COPY (
SELECT bucket, n_global_snapshots
FROM agg.coverage_15m
WHERE bucket >= :'window_start'::timestamptz
  AND bucket < :'window_end'::timestamptz
  AND n_global_snapshots >= 5
ORDER BY bucket
) TO STDOUT WITH CSV HEADER;
