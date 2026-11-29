-- Airport candidates for the nearest-airport-ahead baseline (M4.10).
--   psql "$DATABASE_URL" -c "\copy (SELECT icao, lat, lon, type FROM ref.airports WHERE type IN ('large_airport','medium_airport')) TO 'airports.csv' WITH CSV HEADER"
SELECT icao, lat, lon, type
FROM ref.airports
WHERE type IN ('large_airport', 'medium_airport')
ORDER BY icao;
