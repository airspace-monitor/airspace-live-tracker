# ETA baselines — B0 / B1

This directory holds the M4.6 ETA data/feature/baseline layer. It does **not** train the M4.7
LightGBM quantile model.

## Data and split

- Label: `core.flights.arrived_at` with `arr_source = 'observed'`.
- Rows: snapshots of a labelled flight while it was an inbound candidate for its arrival airport
  (the rule lives in `ml/eta/features.py`).
- Target: `arrived_at − snapshot_time` in seconds.
- Split: time-based; train before the last full UTC week, test that week. Never random.

## Features

`dataset.sql` extracts the kinematics and weather/context fields defined in
[docs/06-ml.md](../../docs/06-ml.md#2--arrival-time-eta): distance, ground speed, QNH-corrected
height, vertical rate, track/bearing difference, hour/day, METAR fields, arrivals in the previous
30 minutes and aircraft type. Runway wind components are derived from `wind_dir_deg`,
`wind_speed_ms` and `ref.runways` with `features.wind_component_ms`.

## Baselines

- **B0:** `distance / ground_speed`.
- **B1:** median time-to-touchdown in the training rows for the same airport and 25 km distance
  band.

Both are computed by `ml.eta.baselines`; B1 is learned only from the training side of the split.

## Running

```bash
psql "$DATABASE_URL" -f ml/eta/dataset.sql > /tmp/eta.csv
uv run python -m ml.eta.runner /tmp/eta.csv
```

The CSV extractor is intentionally a read-only `COPY`; it does not write to the database.
