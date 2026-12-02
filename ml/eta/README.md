# ETA data, baselines and training

This directory holds the M4.6 ETA data/feature/baseline layer and the M4.7 LightGBM training
pipeline. M4.8 serves the promoted p50 model in the stream-worker and the Arrivals panel; the
weekly `train_eta` Dagster job logs challengers and applies the promotion rule.

## Data and split

- Label: `core.flights.arrived_at` with `arr_source = 'observed'`.
- Rows: snapshots of a labelled flight while it was an inbound candidate for its arrival airport
  (the rule lives in `ml/eta/features.py`).
- Target: `arrived_at − snapshot_time` in seconds.
- Split: whole flights by arrival time. Train flights arrive before the hold-out; test flights
  arrive in the hold-out window. Never split a flight's snapshots across train and test.

## Features

The safe extractor is `extract_day.sql`, run one UTC day at a time by `extract_range.sh`. It
contains distance, ground speed, QNH-corrected height, vertical rate, track/bearing difference,
hour/day, METAR fields and aircraft type. It deliberately omits the expensive `aircraft_50km`
correlated count. `dataset.sql` is the older 28-day full extractor and is **not safe to run on the
production primary**; it caused a PostgreSQL OOM/crash recovery.

## Baselines

- **B0:** `distance / ground_speed`.
- **B1:** median time-to-touchdown in the training rows for the same airport and **25 km** distance
  band, with an airport-wide median fallback for unseen bands.
- The three coarse bands (0–50, 50–150, 150–400 km) are for reporting only.

Both are computed by `ml.eta.baselines`; B1 is learned only from the training side of the split.

## M4.7 training

Extract one day at a time (safe bounds, timeout, no parallel workers):

```bash
DATABASE_URL=postgresql://... \
  bash ml/eta/extract_range.sh 2026-11-25 2026-12-01 /tmp/eta_features.csv
```

Then train:

```bash
uv run python -m ml.eta.train /tmp/eta_features.csv \
  --holdout-start 2026-11-28T00:00:00Z \
  --holdout-end 2026-12-01T00:00:00Z \
  --output-dir /tmp/eta-model
```

The trainer:

- assigns whole flights to train or test by `arrived_at`;
- trains LightGBM quantile models for p10, p50 and p90;
- enforces `p10 <= p50 <= p90`;
- evaluates p50 MAE, p10–p90 coverage and B0/B1 on the same test rows;
- writes `metrics.json`, `features.json` and the three model files.

For the final time split, omit both hold-out flags; the default is the last full UTC week. A model
must beat B1 on that final hold-out before promotion.

## Serving the model

M4.8 prefers the MLflow `models:/eta@champion` alias and reloads it every 10 minutes. If no
champion exists, or MLflow is unreachable, it falls back to `/srv/airspace/models/eta`. To install a
manual fallback, copy the artifact directory to the VM:

```bash
sudo mkdir -p /srv/airspace/models/eta
sudo cp /path/to/artifacts-final/* /srv/airspace/models/eta/
```

The stream-worker manifest mounts `/srv/airspace/models/eta` at `/models/eta` and sets
`ETA_MODEL_DIR=/models/eta`; it also sets `MLFLOW_TRACKING_URI`, `ETA_MLFLOW_MODEL` and
`ETA_RELOAD_SECONDS`. The directory must contain:

```text
eta_p10.txt
eta_p50.txt
eta_p90.txt
features.json
categories.json
metrics.json
```

If the files are absent, `ETA_MODEL_DIR` is unset, or the model cannot load, the stream-worker
logs `eta_model_not_loaded` and keeps processing events; the map and event feed are unaffected.
Trainer artifacts now include `categories.json`; for an existing artifact directory, generate it
from the same training split before deploying.

## Running the baseline evaluator

```bash
uv run python -m ml.eta.runner /tmp/eta_features.csv \
  --holdout-start 2026-11-28T00:00:00Z \
  --holdout-end 2026-12-01T00:00:00Z
```

The extractor is a read-only `COPY`; it does not write to the database.
