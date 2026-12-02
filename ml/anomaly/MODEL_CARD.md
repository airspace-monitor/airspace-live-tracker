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

There is no ground-truth label for unusual airspace traffic ([06-ml.md](../../docs/06-ml.md#1--unusual-traffic-anomaly-detection)). Evaluation therefore combines two checks on real production data:

1. **Real hold-out week evaluation (`ml/anomaly/holdout_eval.py`):**
   - Extracts 35 days of real 15-minute `agg.traffic_h3_15m` + `agg.coverage_15m` (`extract_window.sql`, `extract_coverage.sql`).
   - Builds a leak-free 28-day hour-of-week baseline strictly from `[holdout_start - 28d, holdout_start)` with D18 zero-padding.
   - Scores every covered 15-minute bucket in the unmodified 7-day hold-out window with the exact production rules (including D18 empty-cell `observed = 0` low detection, 7-day weekday/weekend cold-start fallback, consecutive-15-min persistence, H3 `grid_disk(k=1)` clustering and Europe-box `anomaly_start` events) to report **ordinary-week flags/day and events/day**.
   - Injects ±30% to ±80% density perturbations lasting 1–3 hours (4–12 consecutive 15-minute buckets) in both `high` and `low` directions directly into the **real** hold-out observations and reports both strict precision (all real background persistent flags treated as false positives) and background-adjusted precision alongside recall per scenario.
2. **Qualitative real-event log (`ml/anomaly/qualitative_events.sql`):**
   - Pulls live `anomaly_start`/`anomaly_end` clusters joined with country (`ref.h3_r4_country`) and concurrent target-airport `core.metar` weather to cross-check major clusters against real storms, closures or OpenSky receiver outages.

### Production hold-out run (pending VM extract)

Run on the VM once at least 35 days of `agg.traffic_h3_15m` exist:

```bash
psql "$DATABASE_URL" -v window_start=2026-10-29T00:00:00Z -v window_end=2026-12-03T00:00:00Z \
  -f ml/anomaly/extract_window.sql > /tmp/anomaly_traffic.csv
psql "$DATABASE_URL" -v window_start=2026-10-29T00:00:00Z -v window_end=2026-12-03T00:00:00Z \
  -f ml/anomaly/extract_coverage.sql > /tmp/anomaly_coverage.csv
uv run python -m ml.anomaly.holdout_eval \
  --traffic /tmp/anomaly_traffic.csv \
  --coverage /tmp/anomaly_coverage.csv \
  --holdout-start 2026-11-26T00:00:00Z \
  --holdout-end 2026-12-03T00:00:00Z \
  --output /tmp/anomaly_holdout_metrics.json

psql "$DATABASE_URL" -v window_start=2026-11-26T00:00:00Z -v window_end=2026-12-03T00:00:00Z \
  -f ml/anomaly/qualitative_events.sql > /tmp/anomaly_events.csv
```

> **Note on earlier 2026-12-01 calibration run:** The initial check (`ml/anomaly/synthetic_eval.py`) simulated normal traffic within `±1 MAD` of 2,000 sampled baselines over a 4-step loop and gave precision/recall = 1.00. Because `±1 MAD` caps `|z| <= 0.67`, non-injected false positives were mathematically impossible. Those numbers must **not** be quoted as production performance; `holdout_eval.py` replaces that check.

### Scorer fixes (2026-12-02)

- Fixed an inverted weekday/weekend encoding in `_cold_start` (`orchestrator/anomalies.py`).
- Added D18 empty-cell (`observed = 0`) scoring for baseline cells with `median_density >= 2.0` so cells going completely empty can be flagged as `low`.
- Made bucket re-scoring idempotent by clearing prior `ml.anomalies` rows for that bucket inside the write transaction.

### Qualitative event check (to be filled from `qualitative_events.sql`)

| UTC time | Region / H3 | Direction & z | Cluster cells | Concurrent METAR / cause | Assessment |
|---|---|---|---:|---|---|
| _pending VM query_ | | | | | |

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
