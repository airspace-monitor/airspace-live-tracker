# Unusual-traffic model card (v1)

## Intended use

Answer: is traffic in this H3 cell unusually high or low for this hour of the week?

The output is an exploratory heatmap and anomaly events, not a safety, capacity or operational
decision system. A low cell may be a receiver coverage gap.

## Method

- Unit: `(h3_r4 cell, 15-minute bucket)`, H3 resolution 4.
- Signal: `n_obs / n_global_snapshots` from `agg.traffic_h3_15m` and `agg.coverage_15m`.
- Baseline: median and MAD for the same cell and hour of week from the last 28 days
  (`agg.baseline_h3_how`), with at least 3 weeks.
- Cold start: same hour of day over the previous 7 days, split weekday/weekend, when the
  hour-of-week baseline has fewer than 3 weeks.
- Robust z: `(observed - median) / (1.4826 * MAD + 0.05)`.
- Flag: `|z| >= 3` and `max(observed, expected) >= 2`.
- Persistence: flagged in the same direction in the previous bucket.
- Clusters: persistent same-direction cells connected by H3 neighbours (`grid_disk` k=1); the
  anchor is the cell with the largest absolute z.
- Events: `anomaly_start` / `anomaly_end` for clusters whose anchor is in the Europe box.

Implementation: `services/orchestrator/src/orchestrator/anomalies.py`.

## Evaluation

The M4.4 harness is in `ml/anomaly/evaluate.py`:

- inject synthetic +30% to +80% density changes into random cells for 1–3 hours;
- report precision and recall of persistent flags;
- report anomaly events per day on ordinary weeks.

The harness is intentionally separate from the live scorer so the same cell/bucket truth can be
used by the model card and tests.

Current status: the scorer and harness are implemented and unit-tested. A synthetic calibration run
on 2026-12-01 used 2,000 real hour-of-week baseline rows sampled from `agg.baseline_h3_how` with
`n_weeks >= 3`, simulated four weeks of observations, and injected consecutive two-bucket +60%
anomalies into 10% of cells:

| Metric | Value |
|---|---:|
| Baseline cells | 2,000 |
| Injected persistent cells | 127 |
| Persistent flags | 127 |
| Precision | 1.00 |
| Recall | 1.00 |
| Persistent flags/day | 31.75 |

That perfect separation is expected because the injection is deliberately large; it is a calibration
check, not evidence of real-world precision. The harness is in `ml/anomaly/synthetic_eval.py`; a
separate production hold-out injection remains the final validation step. Do not quote
precision/recall as production performance.

The first live scoring buckets produced 11 `anomaly_start` events; they have not yet been labelled
against real storms/closures, so the qualitative event list remains to be built.

## Known limitations

- No ground truth; real anomalies (storms, closures, strikes) must be reviewed qualitatively.
- Receiver outages look like genuinely quiet traffic; low events carry a coverage-gap warning.
- H3 r4 cells average ~1,770 km², so local airport effects are coarse.
- The cold-start baseline is weaker and is labelled “baseline warming up”.
- The scorer does not rescale historical buckets.

## Reproduce

```bash
uv run pytest ml/anomaly/tests services/orchestrator/tests/test_anomalies.py -q
```

The live scorer runs every 15 minutes at +2 minutes; the UI fetches `GET /anomalies?bucket=latest`.
