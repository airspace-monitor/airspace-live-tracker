# ETA model card

## Intended use

Estimate the remaining time to touchdown for inbound flights to LOWW, LZIB and LHBP. The promoted
p50 LightGBM model is served by the stream-worker and shown in the Arrivals panel; the p10-p90
interval is experimental because coverage is 0.757.

## Data

- Label: `core.flights.arrived_at`, `arr_source = 'observed'`.
- Training rows: snapshots while the flight is an inbound candidate for its arrival airport.
- Split: whole flights by arrival time; train before the hold-out, test in the hold-out window.
- Sampling precision: roughly ±90 seconds because the collector polls every 90 seconds.

## Features

Kinematics (distance, speed, QNH-corrected height, vertical rate, track/bearing difference), context
(hour/day, recent arrivals), weather (wind, visibility, ceiling, flight category) and aircraft
type/category. The rules are in `ml/eta/features.py`; the safe extractor is
`ml/eta/extract_day.sql` / `extract_range.sh`.

## Baselines

| Baseline | Definition |
|---|---|
| B0 | distance / ground speed |
| B1 | median time-to-touchdown by airport and **25 km** distance band; airport-wide median fallback for unseen bands |

The three coarse bands (0–50, 50–150, 150–400 km) are for reporting only.

## Results

B0/B1 metrics are produced by:

```bash
DATABASE_URL=postgresql://... \
  bash ml/eta/extract_range.sh 2026-11-25 2026-12-01 /tmp/eta_features.csv
uv run python -m ml.eta.runner /tmp/eta_features.csv \
  --holdout-start 2026-11-28T00:00:00Z \
  --holdout-end 2026-12-01T00:00:00Z
```

The result JSON contains overall and per-band MAE for B0 and B1. The card must be updated with the
final numbers before a model is promoted.

## Known limitations

- 90 s sampling limits label precision.
- The candidate rule cannot predict long holdings or runway changes.
- B1 falls back to the airport-wide median for unseen 25 km bands; those rows are counted in B1.
- Destinations do not determine which flights receive an ETA.
- The current training window is short because observed labels start on 2026-11-25.

## Final candidate run — 2026-11-30

This is the selected model for the class demo. It uses the full safe feature extractor (16
features; no `aircraft_50km`/`arrivals_30m`) and the final rebuilt label window. It is still a
limited-history evaluation, not a full-month hold-out.

| Item | Value |
|---|---|
| Window | 2026-11-11 to 2026-11-30 |
| Train | arriving before 2026-11-23; 70,068 rows |
| Test | arriving 2026-11-23 to 2026-11-30; 50,858 rows |
| Rows after hold-out | 8,018 excluded |
| B0 MAE | 7.54 min |
| B1 MAE (25 km bands) | 2.49 min |
| B1 by reporting band | 0–50 km 2.00 min; 50–150 km 2.41 min; 150–400 km 3.00 min |
| Model p50 MAE | **1.65 min** |
| Model by reporting band | 0–50 km 0.65 min; 50–150 km 1.82 min; 150–400 km 2.36 min |
| p10–p90 coverage | **0.757** (target 0.80) |
| `beats_b1` | true |
| Status | Selected final candidate; p50 is usable, interval is not yet calibrated |

The model’s point estimate beats B1 by about 34%. Coverage improved from 0.642 → 0.717 → 0.757 as
more labels were rebuilt, but it is still below 0.80. Serve p50 as the estimate unless the interval
is calibrated; do not present the raw p10–p90 range as an 80% range.

No more rebuilds are planned for this model. It is served from `/srv/airspace/models/eta` by the
stream-worker (M4.8); the weekly `train_eta` job logs challengers to MLflow and only moves the
`champion` alias if they beat both B1 and the promoted `ops.model_runs` baseline.
