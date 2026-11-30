# ETA model card

## Intended use

Estimate the remaining time to touchdown for inbound flights to LOWW, LZIB and LHBP. The first
stage is the B0/B1 baseline; the promoted LightGBM model is M4.7. The model is not served until it
beats B1 on the final hold-out.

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

## Limited-history run — 2026-11-30

This run validates the training pipeline; it is **not** the final last-full-week hold-out. It uses
the full safe feature extractor (16 features; no `aircraft_50km`/`arrivals_30m`).

| Item | Value |
|---|---|
| Window | 2026-11-25 to 2026-11-30 |
| Train | arriving before 2026-11-28; 19,780 rows |
| Test | arriving 2026-11-28 to 2026-12-01; 23,092 rows |
| B0 MAE | 7.12 min |
| B1 MAE (25 km bands) | 2.37 min |
| B1 by reporting band | 0–50 km 1.85 min; 50–150 km 2.29 min; 150–400 km 2.90 min |
| Model p50 MAE | **1.59 min** |
| Model by reporting band | 0–50 km 0.59 min; 50–150 km 1.67 min; 150–400 km 2.35 min |
| p10–p90 coverage | **0.642** (target 0.80) |
| `beats_b1` | true |
| Status | Beats B1 on p50; interval coverage is too low; not promoted |

The model’s point estimate beats B1 on this limited-history split, but the p10–p90 range is not yet
usable as an 80% range. Calibrate or widen the interval before displaying it in the Arrivals UI.

The final ETA model must beat B1 on the final time-based hold-out, not on this limited-history run.
