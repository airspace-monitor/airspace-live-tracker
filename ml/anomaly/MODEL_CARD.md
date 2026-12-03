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

### Production hold-out run — 2026-12-03

Evaluated on the full 35-day production extract (`2026-10-29T00:00Z` to `2026-12-03T00:00Z`):
28-day leak-free baseline (`2026-10-29` → `2026-11-26`, `3,737,737` entries, `1,386,074` mature
with `n_weeks >= 3`) evaluated on the 7-day hold-out (`2026-11-26` → `2026-12-03`, `670 / 672`
covered 15-minute buckets = 99.7% coverage).

#### Ordinary-week alert rate (unmodified real traffic)

| Metric | Value |
|---|---:|
| Hold-out window | 2026-11-26 to 2026-12-03 (7.0 days, 670 buckets) |
| Total flags (global) | 57,443 (**8,206.1 / day**) |
| Persistent flags (global) | 16,820 (**2,402.9 / day**) |
| High persistent flags | 1,659.1 / day |
| Low persistent flags | 743.7 / day (incl. 391 empty-cell `observed = 0` flags) |
| Europe `anomaly_start` events | 1,751 (**250.1 / day**) |

#### Real-background synthetic injection (±30–80%, 1–3 h episodes)

Injected 40–60 disjoint 1–3 h (4–12 consecutive 15-minute bucket) episodes directly onto the real
hold-out observations. Strict precision treats all 16,820 real background persistent flags as false
positives; background-adjusted precision measures only newly triggered false positives outside the
injected episodes.

| Scenario | Direction | Magnitude | Injected persistent | True positives | Recall | Strict precision | Bg-adjusted precision |
|---|---|---:|---:|---:|---:|---:|---:|
| `high_30pct` | high | +30% | 302 | 11 | 0.036 | 0.0007 | 1.000 |
| `high_60pct` | high | +60% | 274 | 26 | 0.095 | 0.0015 | 1.000 |
| `high_80pct` | high | +80% | 268 | 9 | 0.034 | 0.0005 | 0.818 |
| `low_40pct` | low | −40% | 261 | 19 | 0.073 | 0.0011 | 1.000 |
| `low_60pct` | low | −60% | 266 | 49 | 0.184 | 0.0029 | 0.980 |
| `low_80pct` | low | −80% | 261 | 50 | 0.192 | 0.0030 | 0.962 |
| `mixed_30_80pct` | both | ±30–80% | 399 | 40 | 0.100 | 0.0024 | 1.000 |

**Interpretation:**
- Background alert volume is high (~250 Europe `anomaly_start` events/day) because only 37% of
  `(cell, hour_of_week)` entries are mature (`n_weeks >= 3`), `MAD` frequently collapses to `0` on
  quieter/overnight cells (so the `0.05` floor turns 2–4 aircraft into `z = +40σ` to `+88σ`), and
  traffic counts are right-skewed so symmetric `±3σ` flags the upper tail >2× more than the lower
  tail.
- Recall on ±30–80% shifts is modest (3.4%–19.2%) because `|z| >= 3` (`~4.45 × MAD`) requires a
  >100% density swing on medium-variance cells; only low-variance busy corridors clear `3σ` on
  ±60–80% changes.
- These real numbers directly motivate Stretch S2 (STL / Isolation Forest with a tighter alert
  budget) and supersede the earlier 2026-12-01 `synthetic_eval.py` check (which simulated noise
  inside `±1 MAD`, making false positives impossible and giving artificial 1.00/1.00).

### Scorer fixes (2026-12-02)

- Fixed an inverted weekday/weekend encoding in `_cold_start` (`orchestrator/anomalies.py`).
- Added D18 empty-cell (`observed = 0`) scoring for baseline cells with `median_density >= 2.0` so
  cells going completely empty can be flagged as `low`.
- Made bucket re-scoring idempotent by clearing prior `ml.anomalies` rows for that bucket inside
  the write transaction.

### Qualitative event check (from `qualitative_events.sql`, 2026-12-01 → 2026-12-02)

| UTC time | Region / H3 | Direction & z | Cluster cells | Concurrent target METAR | Assessment |
|---|---|---|---:|---|---|
| 2026-12-02 03:15Z | Paris / CDG, France (`841fb43ffffffff`, 49.09, 2.56) | high, `+74σ` | 1 | LOWW VFR, LZIB VFR, LHBP MVFR | Single-cell overnight `MAD = 0` spike (`3.7 / 0.05 = 74`); noise from 0.05 smoothing floor rather than a major disruption |
| 2026-12-02 07:15Z–10:30Z | Romania & Black Sea (`841e567ffffffff`, `842d049ffffffff`) | high, `+40σ` to `+48σ` | 1 | **LOWW IFR**, **LZIB IFR/MVFR**, LHBP MVFR | Flagged during Central/Eastern Europe IFR morning; exact integer `z` (`40`, `48`) indicates `MAD = 0` corridor shift / receiver coverage change |
| 2026-12-01 16:00Z–20:45Z | St. Petersburg, Russia (`8411061ffffffff`, `8411317ffffffff`, 59.79, 30.31) | high, `+60σ` | 1 | LOWW VFR, LZIB VFR, LHBP MVFR | Repeated `z = 60` (`3.0 / 0.05`) in sparse OpenSky coverage; likely volunteer receiver coming online rather than real traffic surge |
| 2026-12-02 15:15Z | Switzerland (`841f9cbffffffff`, 46.52, 7.58) & Romania (`841eed7ffffffff`) | high, `+29.4σ` / `+40σ` | 2 | LOWW VFR, LZIB VFR, LHBP MVFR | Multi-cell (2-cell) afternoon clusters over Alpine/SE Europe en-route corridors |

*(Reproduce with `ml/anomaly/extract_window.sql`, `extract_coverage.sql`, `qualitative_events.sql`, and `python -m ml.anomaly.holdout_eval`.)*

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
