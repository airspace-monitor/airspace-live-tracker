# ETA model card (baseline stage)

## Intended use

Estimate the remaining time to touchdown for inbound flights to LOWW, LZIB and LHBP. The first
stage is the B0/B1 baseline; the promoted LightGBM model is M4.7.

## Data

- Label: `core.flights.arrived_at`, `arr_source = 'observed'`.
- Training rows: snapshots while the flight is an inbound candidate for its arrival airport.
- Split: time-based, train before the last full UTC week and test on that week.
- Sampling precision: roughly ±90 seconds because the collector polls every 90 seconds.

## Features

Kinematics (distance, speed, QNH-corrected height, vertical rate, track/bearing difference), context
(hour/day, recent arrivals), weather (wind, visibility, ceiling, flight category) and aircraft
type/category. The exact rules are in `ml/eta/features.py` and `ml/eta/dataset.sql`.

## Baselines

| Baseline | Definition |
|---|---|
| B0 | distance / ground speed |
| B1 | median time-to-touchdown by airport and 25 km distance band |

## Results

Live B0/B1 metrics are produced by:

```bash
psql "$DATABASE_URL" -f ml/eta/dataset.sql > /tmp/eta.csv
uv run python -m ml.eta.runner /tmp/eta.csv
```

The result JSON contains overall and per-band MAE for B0 and B1. This card must be updated with
those numbers before a model is promoted. No trained model is served yet; the aircraft card’s ETA
remains a placeholder until M4.7/M4.8.

## Known limitations

- 90 s sampling limits label precision.
- The candidate rule cannot predict long holdings or runway changes.
- B1 is only available for airport/band combinations present in the training window.
- Destinations do not determine which flights receive an ETA.
