# ETA model card

## Intended use

Estimate the remaining time to touchdown for inbound flights to LOWW, LZIB and LHBP. The promoted
LightGBM quantile champion (`eta@champion`) is served by the stream-worker and shown in the Arrivals
panel and aircraft card with both `p50` and CQR-calibrated `p10–p90` intervals (`0.818` hold-out
coverage across all distance bands).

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

## Final CQR-calibrated run — 2026-12-03 (`eta@local-20261203T130805Z`)

Split Conformalized Quantile Regression (`ml/eta/calibration.py`, `method = cqr_by_band`,
`alpha = 0.20`) applied on the exact same `2026-11-11` → `2026-11-30` rebuilt label window:

- `p50` trains on **100%** of the training window (4,626 flights / 70,068 rows), preserving point
  MAE identically (`1.655 min`, **33.5% better than B1** and **78.1% better than B0**).
- `p10` and `p90` train on the chronological first 80% of training flights and are calibrated on
  the most recent 20% pre-holdout flights (`925` flights / `14,375` rows, zero flight leakage).
- Per-band conformal shifts (`calibration.json`): `0–50 km: +3.9 s`, `50–150 km: +16.6 s`,
  `150–400 km: +30.0 s` (global fallback `+11.1 s`).

| Item | Value |
|---|---|
| Window | 2026-11-11 to 2026-11-30 |
| Train | arriving before 2026-11-23; 70,068 rows (4,626 flights; 925 flights / 14,375 rows CQR cal) |
| Test | arriving 2026-11-23 to 2026-11-30; 50,858 rows (3,226 flights) |
| B0 MAE | 7.542 min |
| B1 MAE (25 km bands) | 2.490 min |
| **Model p50 MAE** | **1.655 min** (`beats_b1 = true`) |
| Raw p10–p90 coverage | 0.763 (mean width 5.21 min) |
| **Calibrated p10–p90 coverage** | **0.818** (target 0.80 ± 0.05; mean width **5.79 min**) |
| `interval_calibrated` | **true** |

#### Per-distance-band breakdown (hold-out)

| Band | n | B1 MAE | Model p50 MAE | Raw coverage | Calibrated coverage | CQR shift `q_hat` | Mean width |
|---|---:|---:|---:|---:|---:|---:|---:|
| `0–50 km` | 15,208 | 2.00 min | **0.65 min** | 0.769 | **0.825** | +3.9 s | 2.15 min |
| `50–150 km` | 18,167 | 2.41 min | **1.82 min** | 0.774 | **0.819** | +16.6 s | 6.45 min |
| `150–400 km` | 17,483 | 3.00 min | **2.36 min** | 0.746 | **0.812** | +30.0 s | 8.26 min |

Every distance band lands inside the `0.80 ± 0.05` target with only +35 s wider mean interval
overall (`5.21 → 5.79 min`). `ml/eta/predictor.py` loads `calibration.json` automatically, and
weekly `train_eta` evaluates challengers against the active champion on the **same hold-out split**.

*(Pre-CQR baseline run on 2026-11-30 had identical p50 MAE 1.65 min and uncalibrated coverage
0.757.)*
