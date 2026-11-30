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

## M4.7 training

The safe feature extractor is `dataset_features.sql`; it deliberately omits the expensive
`aircraft_50km` and `arrivals_30m` correlated counts. Start with this smaller extractor, verify the
baseline, then add those context features as a separate batch pass.

```bash
psql "$DATABASE_URL" -f ml/eta/dataset_features.sql > /tmp/eta_features.csv

uv run python -m ml.eta.train /tmp/eta_features.csv \
  --holdout-start 2026-11-28T00:00:00Z \
  --output-dir /tmp/eta-model
```

The trainer:

- assigns whole flights to train or test by `arrived_at`;
- trains LightGBM quantile models for p10, p50 and p90;
- enforces `p10 <= p50 <= p90`;
- evaluates p50 MAE, p10–p90 coverage and B0/B1 on the same test rows;
- writes `metrics.json`, `features.json` and the three model files.

For the final time split, omit `--holdout-start`; the default is the last full UTC week. A model
must beat B1 on that final hold-out before promotion.

## Running

```bash
psql "$DATABASE_URL" -f ml/eta/dataset.sql > /tmp/eta.csv
uv run python -m ml.eta.runner /tmp/eta.csv
```

The CSV extractor is intentionally a read-only `COPY`; it does not write to the database.
