"""Production hold-out evaluation for anomaly detection v1 (docs/06-ml.md#1, M4.4).

Unlike the toy `synthetic_eval.py` check, this evaluator operates on real 15-minute
`agg.traffic_h3_15m` + `agg.coverage_15m` extracts:

1. Builds a leak-free 28-day hour-of-week baseline strictly from
   `[holdout_start - 28d, holdout_start)`, with D18 zero-padding for covered buckets where a cell
   had no row.
2. Scores every covered 15-minute bucket in `[holdout_start, holdout_end)` with the exact
   production rules (`robust_z`, `|z| >= 3`, `max(observed, expected) >= 2`, D18 empty-cell
   `observed = 0`, 7-day weekday/weekend cold-start fallback, consecutive-bucket persistence,
   H3 `grid_disk(k=1)` clustering and Europe-box `anomaly_start` events).
3. Reports ordinary-week alert rates (flags/day, persistent flags/day, events/day) on the
   unmodified real hold-out week.
4. Injects realistic ±30% to ±80% density perturbations lasting 1–3 hours (4–12 consecutive
   15-minute buckets) directly into the real hold-out observations and reports precision/recall
   of persistent flags against real background noise.
"""

from __future__ import annotations

import argparse
import csv
import json
import random
from array import array
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from statistics import median

from ml.anomaly.evaluate import Flag, Injection, precision_recall

BUCKET = timedelta(minutes=15)
BASELINE_LOOKBACK = timedelta(days=28)
COLD_LOOKBACK = timedelta(days=7)
MIN_SNAPSHOTS = 5
MIN_WEEKS = 3
Z_THRESHOLD = 3.0
MIN_MAGNITUDE = 2.0
EUROPE_BOX = (34.0, 72.0, -25.0, 45.0)


@dataclass(frozen=True, slots=True)
class HowBaseline:
    median: float
    mad: float
    n_weeks: int


@dataclass(frozen=True, slots=True)
class ScoredFlag:
    h3_r4: int
    bucket: datetime
    observed: float
    expected: float
    z: float
    direction: str
    persistent: bool
    baseline_kind: str


@dataclass(frozen=True, slots=True)
class InjectionScenario:
    name: str
    pct_min: float
    pct_max: float
    direction: str  # "high", "low", or "both"
    episodes: int = 40
    min_buckets: int = 4  # 1 hour
    max_buckets: int = 12  # 3 hours


DEFAULT_SCENARIOS: tuple[InjectionScenario, ...] = (
    InjectionScenario("high_30pct", 0.30, 0.30, "high"),
    InjectionScenario("high_60pct", 0.60, 0.60, "high"),
    InjectionScenario("high_80pct", 0.80, 0.80, "high"),
    InjectionScenario("low_40pct", -0.40, -0.40, "low"),
    InjectionScenario("low_60pct", -0.60, -0.60, "low"),
    InjectionScenario("low_80pct", -0.80, -0.80, "low"),
    InjectionScenario("mixed_30_80pct", 0.30, 0.80, "both", episodes=60),
)


def parse_utc(raw: str) -> datetime:
    text = raw.strip().replace("Z", "+00:00")
    dt = datetime.fromisoformat(text)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def hour_of_week(bucket: datetime) -> int:
    utc = bucket.astimezone(UTC)
    return (utc.isoweekday() - 1) * 24 + utc.hour


def robust_z(observed: float, expected: float, mad: float) -> float:
    return (observed - expected) / (1.4826 * mad + 0.05)


def should_flag(observed: float, expected: float, z: float) -> bool:
    return abs(z) >= Z_THRESHOLD and max(observed, expected) >= MIN_MAGNITUDE


def robust_stats(densities: Sequence[float], n_buckets: int) -> tuple[float, float]:
    """Median and MAD of `densities` zero-padded to `n_buckets` covered buckets (D18)."""
    padding = max(0, n_buckets - len(densities))
    values = list(densities) + [0.0] * padding
    if not values:
        return 0.0, 0.0
    mid = median(values)
    return mid, median(abs(v - mid) for v in values)


def build_leak_free_baseline(
    *,
    covered_buckets: Iterable[datetime],
    traffic_by_bucket: Mapping[datetime, Mapping[int, float]],
    holdout_start: datetime,
) -> dict[tuple[int, int], HowBaseline]:
    """Build the 28-day hour-of-week baseline strictly before `holdout_start`."""
    start = holdout_start.astimezone(UTC) - BASELINE_LOOKBACK
    end = holdout_start.astimezone(UTC)

    covered_per_how: Counter[int] = Counter()
    densities: dict[tuple[int, int], list[float]] = defaultdict(list)
    days: dict[tuple[int, int], set[date]] = defaultdict(set)

    for bucket in covered_buckets:
        utc = bucket.astimezone(UTC)
        if not (start <= utc < end):
            continue
        how = hour_of_week(utc)
        covered_per_how[how] += 1
        bucket_date = utc.date()
        for cell, density in traffic_by_bucket.get(utc, {}).items():
            key = (cell, how)
            densities[key].append(density)
            days[key].add(bucket_date)

    baseline: dict[tuple[int, int], HowBaseline] = {}
    for key, values in densities.items():
        _, how = key
        mid, mad = robust_stats(values, covered_per_how[how])
        baseline[key] = HowBaseline(median=mid, mad=mad, n_weeks=len(days[key]))
    return baseline


def _cold_start_for_bucket(
    *,
    bucket: datetime,
    cells: Iterable[int],
    covered_sorted: Sequence[datetime],
    traffic_by_bucket: Mapping[datetime, Mapping[int, float]],
) -> dict[int, tuple[float, float]]:
    """7-day same-hour weekday/weekend median and MAD with D18 zero-padding."""
    utc = bucket.astimezone(UTC)
    start = utc - COLD_LOOKBACK
    is_weekend = utc.isoweekday() >= 6
    matching_buckets = [
        b
        for b in covered_sorted
        if start <= b < utc and b.hour == utc.hour and (b.isoweekday() >= 6) == is_weekend
    ]
    if not matching_buckets:
        return {}
    result: dict[int, tuple[float, float]] = {}
    for cell in cells:
        values = [traffic_by_bucket.get(b, {}).get(cell, 0.0) for b in matching_buckets]
        mid = median(values)
        mad = median(abs(v - mid) for v in values)
        result[cell] = (mid, mad)
    return result


def _count_europe_start_events(
    flags_by_bucket: Mapping[datetime, Sequence[ScoredFlag]],
    holdout_buckets: Sequence[datetime],
) -> int | None:
    """Count Europe-box `anomaly_start` cluster events using H3 `grid_disk(k=1)`."""
    try:
        import h3
    except ImportError:
        return None

    lat_min, lat_max, lon_min, lon_max = EUROPE_BOX

    def inside_europe(cell: int) -> bool:
        lat, lon = h3.cell_to_latlng(h3.int_to_str(cell))
        return lat_min <= lat <= lat_max and lon_min <= lon <= lon_max

    def cluster_persistent(flags: Sequence[ScoredFlag]) -> list[tuple[int, str, tuple[int, ...]]]:
        by_dir: dict[str, dict[int, ScoredFlag]] = defaultdict(dict)
        for flag in flags:
            if flag.persistent:
                by_dir[flag.direction][flag.h3_r4] = flag
        clusters: list[tuple[int, str, tuple[int, ...]]] = []
        for direction, cells in by_dir.items():
            remaining = set(cells)
            while remaining:
                seed_cell = remaining.pop()
                comp = {seed_cell}
                frontier = [seed_cell]
                while frontier:
                    cur = frontier.pop()
                    for neighbour in h3.grid_disk(h3.int_to_str(cur), 1):
                        val = h3.str_to_int(neighbour)
                        if val in remaining:
                            remaining.remove(val)
                            comp.add(val)
                            frontier.append(val)
                anchor = max(comp, key=lambda c: abs(cells[c].z))
                clusters.append((anchor, direction, tuple(sorted(comp))))
        return clusters

    events = 0
    previous_persistent: set[tuple[int, str]] = set()
    prev_bucket: datetime | None = None
    for bucket in holdout_buckets:
        if prev_bucket is not None and bucket - prev_bucket != BUCKET:
            previous_persistent = set()
        bucket_flags = flags_by_bucket.get(bucket, ())
        for anchor, direction, cells in cluster_persistent(bucket_flags):
            if all(
                (cell, direction) not in previous_persistent for cell in cells
            ) and inside_europe(anchor):
                events += 1
        previous_persistent = {
            (flag.h3_r4, flag.direction) for flag in bucket_flags if flag.persistent
        }
        prev_bucket = bucket
    return events


def score_holdout(
    *,
    covered_buckets: Sequence[datetime],
    traffic_by_bucket: Mapping[datetime, Mapping[int, float]],
    baseline: Mapping[tuple[int, int], HowBaseline],
    holdout_start: datetime,
    holdout_end: datetime,
) -> list[ScoredFlag]:
    """Score every covered bucket in `[holdout_start, holdout_end)` with production rules."""
    start = holdout_start.astimezone(UTC)
    end = holdout_end.astimezone(UTC)
    covered_sorted = sorted(b.astimezone(UTC) for b in covered_buckets)
    holdout_buckets = [b for b in covered_sorted if start <= b < end]

    # Index baseline cells per hour_of_week with median >= MIN_MAGNITUDE so empty cells (0)
    # are scored identically to orchestrator.anomalies.score_bucket (D18).
    busy_by_how: dict[int, set[int]] = defaultdict(set)
    for (cell, how), stats in baseline.items():
        if stats.median >= MIN_MAGNITUDE:
            busy_by_how[how].add(cell)

    all_flags: list[ScoredFlag] = []
    previous_by_bucket: dict[datetime, set[tuple[int, str]]] = {}

    for bucket in holdout_buckets:
        how = hour_of_week(bucket)
        observed_map = traffic_by_bucket.get(bucket, {})
        candidate_cells = set(observed_map) | busy_by_how.get(how, set())

        how_baselines: dict[int, HowBaseline] = {}
        missing: list[int] = []
        for cell in candidate_cells:
            entry = baseline.get((cell, how))
            if entry is not None and entry.n_weeks >= MIN_WEEKS:
                how_baselines[cell] = entry
            else:
                missing.append(cell)

        cold = (
            _cold_start_for_bucket(
                bucket=bucket,
                cells=missing,
                covered_sorted=covered_sorted,
                traffic_by_bucket=traffic_by_bucket,
            )
            if missing
            else {}
        )

        prev_flags = previous_by_bucket.get(bucket - BUCKET, set())
        current_flags: set[tuple[int, str]] = set()

        for cell in sorted(candidate_cells):
            if cell in how_baselines:
                exp = how_baselines[cell].median
                mad = how_baselines[cell].mad
                kind = "hour_of_week"
            elif cell in cold:
                exp, mad = cold[cell]
                kind = "cold_start"
            else:
                continue

            obs = observed_map.get(cell, 0.0)
            z = robust_z(obs, exp, mad)
            if not should_flag(obs, exp, z):
                continue
            direction = "high" if z > 0 else "low"
            persistent = (cell, direction) in prev_flags
            current_flags.add((cell, direction))
            all_flags.append(
                ScoredFlag(
                    h3_r4=cell,
                    bucket=bucket,
                    observed=obs,
                    expected=exp,
                    z=z,
                    direction=direction,
                    persistent=persistent,
                    baseline_kind=kind,
                )
            )
        previous_by_bucket[bucket] = current_flags

    return all_flags


def inject_into_holdout(
    *,
    covered_buckets: Sequence[datetime],
    traffic_by_bucket: Mapping[datetime, Mapping[int, float]],
    baseline: Mapping[tuple[int, int], HowBaseline],
    holdout_start: datetime,
    holdout_end: datetime,
    scenario: InjectionScenario,
    seed: int = 20261202,
) -> tuple[dict[datetime, dict[int, float]], list[Injection]]:
    """Inject realistic multi-bucket perturbations directly onto real hold-out observations.

    Returns `(perturbed_traffic_by_bucket, persistent_injection_truth)`, where `truth` contains
    every injected `(cell, bucket, direction)` from the 2nd bucket of each episode onward (the
    exact buckets where a persistent flag should fire).
    """
    start = holdout_start.astimezone(UTC)
    end = holdout_end.astimezone(UTC)
    holdout_buckets = sorted(b.astimezone(UTC) for b in covered_buckets if start <= b < end)
    if len(holdout_buckets) < scenario.min_buckets:
        raise ValueError("hold-out window has too few covered buckets for the requested duration")

    # Find eligible cells: established hour-of-week baseline (n_weeks >= 3) with median >= 2.0
    # in at least one hold-out hour.
    holdout_hows = {hour_of_week(b) for b in holdout_buckets}
    eligible_cells = sorted(
        {
            cell
            for (cell, how), stats in baseline.items()
            if how in holdout_hows and stats.n_weeks >= MIN_WEEKS and stats.median >= MIN_MAGNITUDE
        }
    )
    if not eligible_cells:
        raise ValueError("no eligible baseline cells (n_weeks >= 3, median >= 2.0) in hold-out")

    # Find contiguous runs of covered 15-min buckets inside the hold-out.
    contiguous_runs: list[list[datetime]] = []
    for b in holdout_buckets:
        if contiguous_runs and b - contiguous_runs[-1][-1] == BUCKET:
            contiguous_runs[-1].append(b)
        else:
            contiguous_runs.append([b])
    valid_runs = [run for run in contiguous_runs if len(run) >= scenario.min_buckets]
    if not valid_runs:
        raise ValueError("no contiguous covered run long enough for injection duration")

    rng = random.Random(seed)
    # Copy-on-write: shallow copy the outer mapping and only clone buckets we actually perturb.
    perturbed: dict[datetime, dict[int, float]] = {
        b.astimezone(UTC): cells  # type: ignore[misc]
        for b, cells in traffic_by_bucket.items()
    }
    cloned_buckets: set[datetime] = set()
    used_cell_buckets: set[tuple[int, datetime]] = set()
    persistent_truth: list[Injection] = []

    placed = 0
    attempts = 0
    max_attempts = scenario.episodes * 40
    while placed < scenario.episodes and attempts < max_attempts:
        attempts += 1
        cell = rng.choice(eligible_cells)
        run = rng.choice(valid_runs)
        duration = rng.randint(scenario.min_buckets, min(scenario.max_buckets, len(run)))
        offset = rng.randrange(len(run) - duration + 1)
        episode_buckets = run[offset : offset + duration]

        if any(
            (cell, b + delta) in used_cell_buckets
            for b in episode_buckets
            for delta in (-BUCKET, timedelta(0), BUCKET)
        ):
            continue

        # Ensure the cell actually has an established baseline during the episode.
        if not all(
            (cell, hour_of_week(b)) in baseline
            and baseline[(cell, hour_of_week(b))].n_weeks >= MIN_WEEKS
            and baseline[(cell, hour_of_week(b))].median >= MIN_MAGNITUDE
            for b in episode_buckets
        ):
            continue

        if scenario.direction == "both":
            direction = rng.choice(("high", "low"))
            mag = rng.uniform(abs(scenario.pct_min), abs(scenario.pct_max))
            pct = mag if direction == "high" else -mag
        else:
            direction = scenario.direction
            pct = rng.uniform(scenario.pct_min, scenario.pct_max)

        for idx, b in enumerate(episode_buckets):
            used_cell_buckets.add((cell, b))
            if b not in cloned_buckets:
                perturbed[b] = dict(perturbed.get(b, ()))
                cloned_buckets.add(b)
            bucket_map = perturbed[b]
            base_obs = bucket_map.get(cell, 0.0)
            # Perturb the real observed traffic (anchored to baseline when observed is 0 on high).
            anchor = (
                base_obs
                if base_obs > 0 or direction == "low"
                else baseline[(cell, hour_of_week(b))].median
            )
            new_obs = max(0.0, anchor * (1.0 + pct))
            bucket_map[cell] = new_obs
            if idx >= 1:
                persistent_truth.append(Injection(cell, b, direction))
        placed += 1

    return perturbed, persistent_truth


def evaluate_holdout(
    *,
    covered_buckets: Sequence[datetime],
    traffic_by_bucket: Mapping[datetime, Mapping[int, float]],
    holdout_start: datetime,
    holdout_end: datetime,
    scenarios: Sequence[InjectionScenario] = DEFAULT_SCENARIOS,
    seed: int = 20261202,
    baseline: Mapping[tuple[int, int], HowBaseline] | None = None,
) -> dict[str, object]:
    """Run ordinary-week and real-background injection evaluation on a hold-out window."""
    start = holdout_start.astimezone(UTC)
    end = holdout_end.astimezone(UTC)
    window_days = (end - start).total_seconds() / 86400.0
    if window_days <= 0:
        raise ValueError("holdout_end must be after holdout_start")

    covered_sorted = sorted(b.astimezone(UTC) for b in covered_buckets)
    holdout_buckets = [b for b in covered_sorted if start <= b < end]
    if not holdout_buckets:
        raise ValueError("no covered buckets in the requested hold-out window")

    resolved_baseline = (
        baseline
        if baseline is not None
        else build_leak_free_baseline(
            covered_buckets=covered_sorted,
            traffic_by_bucket=traffic_by_bucket,
            holdout_start=start,
        )
    )

    ordinary_flags = score_holdout(
        covered_buckets=covered_sorted,
        traffic_by_bucket=traffic_by_bucket,
        baseline=resolved_baseline,
        holdout_start=start,
        holdout_end=end,
    )
    ordinary_persistent = [f for f in ordinary_flags if f.persistent]
    ordinary_persistent_keys = {(f.h3_r4, f.bucket, f.direction) for f in ordinary_persistent}

    flags_by_bucket: dict[datetime, list[ScoredFlag]] = defaultdict(list)
    for flag in ordinary_flags:
        flags_by_bucket[flag.bucket].append(flag)
    europe_events = _count_europe_start_events(flags_by_bucket, holdout_buckets)

    ordinary_summary = {
        "holdout_start": start.isoformat(),
        "holdout_end": end.isoformat(),
        "window_days": round(window_days, 3),
        "covered_buckets": len(holdout_buckets),
        "baseline_entries": len(resolved_baseline),
        "baseline_mature_entries": sum(
            1 for v in resolved_baseline.values() if v.n_weeks >= MIN_WEEKS
        ),
        "flags_total": len(ordinary_flags),
        "flags_per_day": round(len(ordinary_flags) / window_days, 3),
        "persistent_flags_total": len(ordinary_persistent),
        "persistent_flags_per_day": round(len(ordinary_persistent) / window_days, 3),
        "high_persistent_flags_per_day": round(
            sum(1 for f in ordinary_persistent if f.direction == "high") / window_days, 3
        ),
        "low_persistent_flags_per_day": round(
            sum(1 for f in ordinary_persistent if f.direction == "low") / window_days, 3
        ),
        "empty_cell_low_flags": sum(
            1 for f in ordinary_flags if f.direction == "low" and f.observed == 0.0
        ),
        "anomaly_start_events_europe": europe_events,
        "anomaly_start_events_per_day": (
            None if europe_events is None else round(europe_events / window_days, 3)
        ),
    }

    scenario_results: list[dict[str, object]] = []
    for idx, scenario in enumerate(scenarios):
        perturbed, truth = inject_into_holdout(
            covered_buckets=covered_sorted,
            traffic_by_bucket=traffic_by_bucket,
            baseline=resolved_baseline,
            holdout_start=start,
            holdout_end=end,
            scenario=scenario,
            seed=seed + idx,
        )
        scored = score_holdout(
            covered_buckets=covered_sorted,
            traffic_by_bucket=perturbed,
            baseline=resolved_baseline,
            holdout_start=start,
            holdout_end=end,
        )
        predicted_persistent = [
            Flag(f.h3_r4, f.bucket, f.direction) for f in scored if f.persistent
        ]
        # Strict precision treats every real background persistent flag as a false positive.
        strict_precision, recall = precision_recall(predicted_persistent, truth)

        # Background-adjusted precision isolates newly triggered flags vs. unmodified week.
        truth_keys = {(item.h3_r4, item.bucket, item.direction) for item in truth}
        predicted_keys = {(f.h3_r4, f.bucket, f.direction) for f in predicted_persistent}
        true_positives = len(predicted_keys & truth_keys)
        new_false_positives = len((predicted_keys - truth_keys) - ordinary_persistent_keys)
        bg_adjusted_precision = (
            0.0
            if (true_positives + new_false_positives) == 0
            else true_positives / (true_positives + new_false_positives)
        )

        scenario_results.append(
            {
                "scenario": scenario.name,
                "direction": scenario.direction,
                "pct_range": [scenario.pct_min, scenario.pct_max],
                "injected_persistent_buckets": len(truth_keys),
                "true_positives": true_positives,
                "total_persistent_flags": len(predicted_keys),
                "background_persistent_flags": len(ordinary_persistent_keys - truth_keys),
                "precision": round(strict_precision, 4),
                "background_adjusted_precision": round(bg_adjusted_precision, 4),
                "recall": round(recall, 4),
            }
        )

    return {
        "ordinary_week": ordinary_summary,
        "scenarios": scenario_results,
    }


def load_coverage_csv(path: Path) -> list[datetime]:
    buckets: list[datetime] = []
    with path.open(newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            if int(row.get("n_global_snapshots", MIN_SNAPSHOTS)) >= MIN_SNAPSHOTS:
                buckets.append(parse_utc(row["bucket"]))
    return sorted(set(buckets))


def load_traffic_csv(path: Path) -> dict[datetime, dict[int, float]]:
    by_bucket: dict[datetime, dict[int, float]] = defaultdict(dict)
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.reader(handle)
        next(reader, None)  # header
        prev_raw = ""
        prev_dt: datetime | None = None
        for raw_bucket, raw_cell, raw_density in reader:
            if raw_bucket != prev_raw:
                prev_raw = raw_bucket
                prev_dt = parse_utc(raw_bucket)
            assert prev_dt is not None
            by_bucket[prev_dt][int(raw_cell)] = float(raw_density)
    return dict(by_bucket)


def evaluate_holdout_from_csvs(
    *,
    traffic_csv: Path,
    coverage_csv: Path,
    holdout_start: datetime,
    holdout_end: datetime,
    scenarios: Sequence[InjectionScenario] = DEFAULT_SCENARIOS,
    seed: int = 20261202,
) -> dict[str, object]:
    """Stream 35-day traffic CSV into a compact baseline + 14-day recent map to avoid OOM.

    Peak memory stays under ~400 MB on global H3 r4 data instead of materializing all 35 days
    as nested Python dicts.
    """
    start = holdout_start.astimezone(UTC)
    end = holdout_end.astimezone(UTC)
    baseline_start = start - BASELINE_LOOKBACK
    cold_start = start - COLD_LOOKBACK

    covered_sorted = load_coverage_csv(coverage_csv)
    covered_baseline = {b for b in covered_sorted if baseline_start <= b < start}
    covered_per_how: Counter[int] = Counter(hour_of_week(b) for b in covered_baseline)

    # Compact 28-day accumulators: float32 arrays + bitmask of distinct UTC dates.
    baseline_densities: dict[tuple[int, int], array] = {}
    baseline_day_mask: dict[tuple[int, int], int] = {}
    recent_traffic: dict[datetime, dict[int, float]] = defaultdict(dict)
    origin_date = baseline_start.date()

    with traffic_csv.open(newline="", encoding="utf-8") as handle:
        reader = csv.reader(handle)
        next(reader, None)  # header: bucket,h3_r4,density
        prev_raw = ""
        bucket: datetime | None = None
        in_baseline = False
        in_recent = False
        how = 0
        day_bit = 0

        for raw_bucket, raw_cell, raw_density in reader:
            if raw_bucket != prev_raw:
                prev_raw = raw_bucket
                bucket = parse_utc(raw_bucket)
                in_baseline = bucket in covered_baseline
                in_recent = cold_start <= bucket < end
                if in_baseline:
                    how = hour_of_week(bucket)
                    day_bit = 1 << max(0, (bucket.date() - origin_date).days)
            if not (in_baseline or in_recent):
                continue

            cell = int(raw_cell)
            density = float(raw_density)
            if in_baseline:
                key = (cell, how)
                arr = baseline_densities.get(key)
                if arr is None:
                    arr = array("f")
                    baseline_densities[key] = arr
                arr.append(density)
                baseline_day_mask[key] = baseline_day_mask.get(key, 0) | day_bit
            if in_recent:
                assert bucket is not None
                recent_traffic[bucket][cell] = density

    # Finalize the 28-day baseline and release the raw accumulators before scoring.
    baseline: dict[tuple[int, int], HowBaseline] = {}
    for key, arr in baseline_densities.items():
        _, key_how = key
        mid, mad = robust_stats(arr, covered_per_how[key_how])
        baseline[key] = HowBaseline(
            median=mid,
            mad=mad,
            n_weeks=baseline_day_mask[key].bit_count(),
        )
    baseline_densities.clear()
    baseline_day_mask.clear()

    # In the 7-day pre-holdout window we only need cells that lack a mature hour-of-week baseline
    # (for cold-start fallback). Dropping mature cells cuts pre-holdout RAM by ~85%.
    immature_cells_by_hour: dict[tuple[int, bool], set[int]] = defaultdict(set)
    for b, cells in recent_traffic.items():
        if start <= b < end:
            b_how = hour_of_week(b)
            h_key = (b.hour, b.isoweekday() >= 6)
            for cell in cells:
                entry = baseline.get((cell, b_how))
                if entry is None or entry.n_weeks < MIN_WEEKS:
                    immature_cells_by_hour[h_key].add(cell)

    for b in list(recent_traffic):
        if b < start:
            needed = immature_cells_by_hour.get((b.hour, b.isoweekday() >= 6))
            if not needed:
                del recent_traffic[b]
            else:
                recent_traffic[b] = {c: v for c, v in recent_traffic[b].items() if c in needed}

    return evaluate_holdout(
        covered_buckets=covered_sorted,
        traffic_by_bucket=recent_traffic,
        holdout_start=start,
        holdout_end=end,
        scenarios=scenarios,
        seed=seed,
        baseline=baseline,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--traffic", type=Path, required=True, help="CSV from extract_window.sql")
    parser.add_argument(
        "--coverage", type=Path, required=True, help="CSV from extract_coverage.sql"
    )
    parser.add_argument("--holdout-start", required=True, help="Hold-out start (ISO UTC)")
    parser.add_argument("--holdout-end", required=True, help="Hold-out end (ISO UTC)")
    parser.add_argument("--seed", type=int, default=20261202)
    parser.add_argument("--output", type=Path, help="Optional path to write JSON results")
    args = parser.parse_args()

    result = evaluate_holdout_from_csvs(
        traffic_csv=args.traffic,
        coverage_csv=args.coverage,
        holdout_start=parse_utc(args.holdout_start),
        holdout_end=parse_utc(args.holdout_end),
        seed=args.seed,
    )
    rendered = json.dumps(result, indent=2, sort_keys=True)
    if args.output:
        args.output.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)


if __name__ == "__main__":
    main()
