# Destination model card

## Intended use

Show the likely arrival airport for an aircraft in the aircraft card. Predictions are estimates
based on the callsign’s recent OpenSky route history; they are not a control or safety system.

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
- the nearest-airport-ahead baseline (large/medium airport within ±30° of track).

Run:

```bash
psql "$DATABASE_URL" -f ml/destination/evaluation.sql > /tmp/destination_eval.csv
psql "$DATABASE_URL" -f ml/destination/airports.sql > /tmp/airports.csv
uv run python -m ml.destination.runner /tmp/destination_eval.csv /tmp/airports.csv
```

The comparison is intentionally against a simple geographic baseline, not against another ML model.

## Results

Live metrics must be filled in from the command above and committed before this card is presented as
a final model card. The evaluation code and a synthetic fixture test are in `ml/destination/`.

## Known failure modes

- Callsigns not seen in the last 28 days have no route.
- Shared callsigns and diverted flights can be wrong.
- Daily route refresh means a new route appears at most one day later.
- Destination predictions do not decide ETA eligibility.

The stretch kinematic re-ranker is not part of this card.
