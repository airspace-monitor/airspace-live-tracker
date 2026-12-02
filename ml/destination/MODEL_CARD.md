# Destination model card

## Intended use

Show the likely arrival airport for an aircraft in the aircraft card. Predictions are estimates
based on the callsign's recent OpenSky route history; they are not a control or safety system.

## Method

`destination_inference` runs every 5 minutes. It joins active `core.flights` with a non-NULL
callsign to `ref.callsign_routes`, ranks destinations by historical share and writes the top 3 to
`ml.dest_predictions` with `method = 'route_lookup'`.

- Probabilities are historical shares, not calibrated confidence.
- No callsign match means no prediction.
- The route table is rebuilt daily from the last 28 days of OpenSky flight lists.

## Evaluation

`evaluation.sql` extracts finalized labelled flights at 10%, 50% and 90% of their observed duration,
with the latest prediction at or before each point and the position/track. `ml.destination.evaluate`
computes:

- top-1 and top-3 accuracy; and
- the nearest-airport-ahead baseline (large/medium airport within +/-30 degrees of track).

Run:

```bash
psql "$DATABASE_URL" -f ml/destination/evaluation.sql > /tmp/destination_eval.csv
psql "$DATABASE_URL" -c "\\copy (SELECT icao, lat, lon, type FROM ref.airports WHERE type IN ('large_airport','medium_airport') ORDER BY icao) TO STDOUT WITH CSV HEADER" > /tmp/airports.csv
uv run python -m ml.destination.runner /tmp/destination_eval.csv /tmp/airports.csv
```

The comparison is intentionally against a simple geographic baseline, not against another ML model.

## Results

Live run on 2026-12-01, full population:

- **716,115 evaluation rows** from **238,705** finalized labelled flights.
- No sampling; the evaluator ran over the complete extract.
- Cases at each progress point: 79,395 / 128,411 / 131,507.

| Progress | n | Top-1 | Top-3 | Nearest-airport baseline |
|---|---:|---:|---:|---:|
| 10% | 79,395 | 0.670 | 0.767 | 0.048 |
| 50% | 128,411 | 0.643 | 0.747 | 0.185 |
| 90% | 131,507 | 0.642 | 0.747 | 0.349 |

The route lookup is much stronger than the nearest-airport baseline at every progress point. Top-1
drops slightly as the flight progresses; this is expected because many route rows have multiple
plausible destinations and the early prediction is already close to the final distribution.

The baseline lookup uses a KD-tree of eligible airports and then applies the exact +/-30 degree
track corridor, so the full-population run finishes in under a minute rather than scanning every
airport for every point.

## Known failure modes

- Callsigns not seen in the last 28 days have no route.
- Shared callsigns and diverted flights can be wrong.
- Daily route refresh means a new route appears at most one day later.
- Destination predictions do not decide ETA eligibility.
- A missing aircraft state at a progress point is skipped; it does not count as a wrong prediction.

The stretch kinematic re-ranker is not part of this card.
