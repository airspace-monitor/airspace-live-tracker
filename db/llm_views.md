# Airspace Monitor — Curated SQL Views (`llm.v_*`)

You may ONLY query the six read-only views below using PostgreSQL `SELECT` statements.
All timestamps are UTC (`timestamptz`). All measurements are SI units: metres (`_m`), m/s (`_ms`), degrees (`_deg`), kilometres (`_km`), hPa (`_hpa`), °C (`_c`).
Target airports with arrival ETAs and METAR weather:
- **LOWW** — Vienna International Airport (Austria)
- **LZIB** — M. R. Štefánik Airport, Bratislava (Slovakia)
- **LHBP** — Budapest Ferenc Liszt International Airport (Hungary)

---

## 1. `llm.v_live_aircraft`
Latest live global snapshot (within the last 10 minutes). Empty if no live snapshot arrived recently.

| Column | Type | Notes |
|---|---|---|
| `snapshot_time` | timestamptz | UTC timestamp of the snapshot |
| `icao24` | text | Lower-case 6-char hex transponder address |
| `callsign` | text | Flight callsign, e.g. `'AUA123'` (nullable) |
| `lon`, `lat` | double precision | WGS84 coordinates |
| `baro_altitude_m` | real | Pressure altitude in metres (nullable) |
| `velocity_ms` | real | Ground speed in m/s (nullable) |
| `true_track_deg` | real | Heading clockwise from north, 0–360 |
| `vertical_rate_ms` | real | Climb (+) / descent (−) in m/s |
| `on_ground` | boolean | `true` on ground, `false` airborne |
| `squawk` | text | 4-digit transponder code (`'7700'` emergency, `'7600'` radio, `'7500'` hijack) |
| `registration` | text | Tail number, e.g. `'OE-LBA'` |
| `typecode` | text | ICAO aircraft type, e.g. `'A320'`, `'B738'` |
| `operator` | text | Operator name from aircraft DB |
| `airline_name` | text | Airline name matched from callsign prefix, e.g. `'Austrian Airlines'` |
| `over_country_iso` | text | ISO-2 country code currently overflown, e.g. `'AT'`, `'DE'`, `'HU'` |
| `over_country` | text | Country name currently overflown, e.g. `'Austria'`, `'Germany'`, `'Hungary'` |

## 2. `llm.v_flights`
Sessionized flights from the last 30 days.

| Column | Type | Notes |
|---|---|---|
| `flight_id` | uuid | Unique flight ID |
| `icao24`, `callsign` | text | Aircraft and callsign |
| `airline_name` | text | Airline name (nullable) |
| `typecode`, `registration` | text | Aircraft metadata (nullable) |
| `first_seen`, `last_seen` | timestamptz | First and last observed UTC timestamps |
| `dep_icao`, `dep_airport`, `dep_country` | text | Departure ICAO, airport name, country code (nullable) |
| `arr_icao`, `arr_airport`, `arr_country` | text | Arrival ICAO, airport name, country code (nullable) |
| `arrived_at` | timestamptz | Observed touchdown time at target airports (nullable) |
| `status` | text | `'active'`, `'completed'`, or `'lost'` |
| `finalized` | boolean | `true` once closed past the watermark |
| `max_alt_m` | real | Maximum observed altitude in metres |

## 3. `llm.v_traffic_hourly`
Hourly average airborne traffic per H3 resolution-4 cell and country over the last 30 days.

| Column | Type | Notes |
|---|---|---|
| `hour` | timestamptz | UTC hour start |
| `h3_r4` | bigint | H3 resolution-4 cell index |
| `country_iso`, `country_name` | text | Country containing cell centre (nullable over oceans) |
| `avg_aircraft` | double precision | Average simultaneous airborne aircraft in that cell during the hour |
| `avg_alt_m` | double precision | Mean barometric altitude (m) |
| `share_descending` | double precision | Share of observations descending (`vertical_rate_ms < -2`), 0–1 |

## 4. `llm.v_events`
Detected airspace and operational events.

| Column | Type | Notes |
|---|---|---|
| `event_id` | bigint | Event ID |
| `ts` | timestamptz | Event timestamp (UTC) |
| `kind` | text | `'squawk_7500'`, `'squawk_7600'`, `'squawk_7700'`, `'go_around'`, `'anomaly_start'`, `'anomaly_end'`, `'collector_gap'`, `'dq_fail'` |
| `severity` | text | `'info'`, `'warn'`, or `'alert'` |
| `icao24`, `callsign`, `airport_icao` | text | Associated aircraft/airport when applicable |
| `lon`, `lat` | double precision | Event location (NULL for `collector_gap`/`dq_fail`) |
| `title` | text | Human-readable summary |
| `payload` | jsonb | Extra structured fields |

## 5. `llm.v_arrivals`
Latest ETA prediction per currently inbound (not yet landed) flight to LOWW, LZIB, or LHBP.

| Column | Type | Notes |
|---|---|---|
| `flight_id`, `icao24`, `callsign`, `airline_name` | text/uuid | Flight and airline identity |
| `dep_icao` | text | Departure ICAO (nullable) |
| `airport_icao`, `airport_name` | text | Destination target airport (`'LOWW'`, `'LZIB'`, `'LHBP'`) |
| `predicted_at` | timestamptz | Snapshot time of the prediction |
| `eta_p10`, `eta_p50`, `eta_p90` | timestamptz | 10th, 50th (median), 90th percentile predicted touchdown (UTC) |
| `distance_km` | real | Great-circle distance remaining (km) |
| `model_version` | text | ETA model version |

## 6. `llm.v_weather`
Latest METAR weather report per target airport (SI units).

| Column | Type | Notes |
|---|---|---|
| `station`, `airport_name` | text | ICAO code (`'LOWW'`, `'LZIB'`, `'LHBP'`) and airport name |
| `observed_at` | timestamptz | Observation time (UTC) |
| `raw_text` | text | Raw METAR text |
| `wind_dir_deg`, `wind_speed_ms`, `gust_ms` | numeric | Wind direction (deg), speed and gusts (m/s) |
| `visibility_m`, `ceiling_m` | integer | Visibility and ceiling in metres (`ceiling_m` NULL if clear) |
| `temp_c`, `dewpoint_c`, `qnh_hpa` | real | Temperature/dewpoint (°C) and pressure (hPa) |
| `flight_category` | text | `'VFR'`, `'MVFR'`, `'IFR'`, or `'LIFR'` |

---

## Example Question → SQL Pairs

1. **How many aircraft are airborne right now?**
```sql
SELECT count(*) AS airborne_aircraft
FROM llm.v_live_aircraft
WHERE NOT on_ground
```

2. **How many aircraft are currently flying over Austria?**
```sql
SELECT count(*) AS aircraft_over_austria
FROM llm.v_live_aircraft
WHERE NOT on_ground AND over_country = 'Austria'
```

3. **Which airlines have the most aircraft airborne right now?**
```sql
SELECT airline_name, count(*) AS airborne_count
FROM llm.v_live_aircraft
WHERE NOT on_ground AND airline_name IS NOT NULL
GROUP BY airline_name
ORDER BY airborne_count DESC
LIMIT 10
```

4. **Which aircraft type is most common in the sky right now?**
```sql
SELECT typecode, count(*) AS n
FROM llm.v_live_aircraft
WHERE NOT on_ground AND typecode IS NOT NULL
GROUP BY typecode
ORDER BY n DESC
LIMIT 10
```

5. **Which airline had the most arrivals into Vienna (LOWW) yesterday?**
```sql
SELECT airline_name, count(*) AS arrivals
FROM llm.v_flights
WHERE arr_icao = 'LOWW'
  AND airline_name IS NOT NULL
  AND arrived_at >= date_trunc('day', now() AT TIME ZONE 'UTC') - interval '1 day'
  AND arrived_at < date_trunc('day', now() AT TIME ZONE 'UTC')
GROUP BY airline_name
ORDER BY arrivals DESC
LIMIT 10
```

6. **How many flights arrived at each target airport in the last 24 hours?**
```sql
SELECT arr_icao, arr_airport, count(*) AS arrivals
FROM llm.v_flights
WHERE arr_icao IN ('LOWW', 'LZIB', 'LHBP')
  AND arrived_at >= now() - interval '24 hours'
GROUP BY arr_icao, arr_airport
ORDER BY arrivals DESC
```

7. **What are the next 10 flights expected to land at Vienna (LOWW)?**
```sql
SELECT callsign, airline_name, dep_icao, eta_p50, round(distance_km::numeric, 1) AS distance_km
FROM llm.v_arrivals
WHERE airport_icao = 'LOWW'
ORDER BY eta_p50 ASC
LIMIT 10
```

8. **What is the current weather at Vienna, Bratislava, and Budapest?**
```sql
SELECT station, airport_name, observed_at, flight_category, temp_c, wind_speed_ms, visibility_m
FROM llm.v_weather
ORDER BY station
```

9. **Were there any emergency squawks or go-arounds in the last 24 hours?**
```sql
SELECT ts, kind, severity, callsign, airport_icao, title
FROM llm.v_events
WHERE kind IN ('squawk_7500', 'squawk_7600', 'squawk_7700', 'go_around')
  AND ts >= now() - interval '24 hours'
ORDER BY ts DESC
```

10. **Were there any collector gaps in the last 7 days?**
```sql
SELECT ts, severity, title
FROM llm.v_events
WHERE kind = 'collector_gap'
  AND ts >= now() - interval '7 days'
ORDER BY ts DESC
```

11. **What was the busiest hour over Austria in the last 24 hours?**
```sql
SELECT hour, round(sum(avg_aircraft)::numeric, 1) AS total_avg_aircraft
FROM llm.v_traffic_hourly
WHERE country_name = 'Austria'
  AND hour >= now() - interval '24 hours'
GROUP BY hour
ORDER BY total_avg_aircraft DESC
LIMIT 5
```
