import csv
from datetime import UTC, datetime, timedelta
from pathlib import Path

import h3
import pytest

from ml.anomaly.holdout_eval import (
    BUCKET,
    InjectionScenario,
    build_leak_free_baseline,
    evaluate_holdout,
    evaluate_holdout_from_csvs,
    score_holdout,
)


def _synthetic_real_dataset() -> tuple[
    list[datetime], dict[datetime, dict[int, float]], datetime, datetime, int, int
]:
    """Build 28 days of baseline + 2 days of hold-out across two Europe H3 cells."""
    holdout_start = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)
    holdout_end = datetime(2026, 11, 29, 12, 0, tzinfo=UTC)
    vienna = h3.str_to_int(h3.latlng_to_cell(48.11, 16.57, 4))
    budapest = h3.str_to_int(h3.latlng_to_cell(47.43, 19.26, 4))

    covered: list[datetime] = []
    traffic: dict[datetime, dict[int, float]] = {}

    # 4 prior weeks of the same 24-hour window so every hold-out hour has n_weeks = 4.
    for weeks_back in (4, 3, 2, 1):
        base = holdout_start - timedelta(days=7 * weeks_back)
        for step in range(96):  # 24 h of 15-min buckets
            b = base + step * BUCKET
            covered.append(b)
            # Small realistic jitter around 10.0 / 8.0 so MAD > 0.
            jitter = ((weeks_back + step) % 3 - 1) * 0.4
            traffic[b] = {
                vienna: 10.0 + jitter,
                budapest: 8.0 - jitter,
            }

    # Hold-out 24 h: mostly normal traffic, PLUS one real background spike in Budapest
    # (steps 4..7) and one complete drop to 0 (missing row, D18) in Vienna (steps 20..23).
    for step in range(96):
        b = holdout_start + step * BUCKET
        covered.append(b)
        row: dict[int, float] = {}
        if not (20 <= step <= 23):
            row[vienna] = 10.0 + (step % 3 - 1) * 0.3
        row[budapest] = 18.0 if 4 <= step <= 7 else 8.0 + (step % 3 - 1) * 0.3
        traffic[b] = row

    return covered, traffic, holdout_start, holdout_end, vienna, budapest


def test_leak_free_baseline_ignores_holdout_buckets() -> None:
    covered, traffic, start, _, vienna, _ = _synthetic_real_dataset()
    # Add an extreme spike inside the hold-out; it must not affect the pre-holdout baseline.
    traffic[start][vienna] = 500.0

    baseline = build_leak_free_baseline(
        covered_buckets=covered,
        traffic_by_bucket=traffic,
        holdout_start=start,
    )

    how = (start.isoweekday() - 1) * 24 + start.hour
    entry = baseline[(vienna, how)]
    assert entry.n_weeks == 4
    assert entry.median == pytest.approx(10.0, abs=0.5)


def test_score_holdout_detects_empty_cells_and_background_spikes() -> None:
    covered, traffic, start, end, vienna, budapest = _synthetic_real_dataset()
    baseline = build_leak_free_baseline(
        covered_buckets=covered,
        traffic_by_bucket=traffic,
        holdout_start=start,
    )

    flags = score_holdout(
        covered_buckets=covered,
        traffic_by_bucket=traffic,
        baseline=baseline,
        holdout_start=start,
        holdout_end=end,
    )

    vienna_low = [f for f in flags if f.h3_r4 == vienna and f.direction == "low"]
    budapest_high = [f for f in flags if f.h3_r4 == budapest and f.direction == "high"]

    assert len(vienna_low) == 4
    assert all(f.observed == 0.0 for f in vienna_low)
    assert sum(1 for f in vienna_low if f.persistent) == 3
    assert len(budapest_high) == 4
    assert sum(1 for f in budapest_high if f.persistent) == 3


def test_evaluate_holdout_reports_real_background_false_positives_in_precision() -> None:
    covered, traffic, start, end, _, _ = _synthetic_real_dataset()
    scenarios = (
        InjectionScenario(
            "high_60pct", 0.60, 0.60, "high", episodes=2, min_buckets=4, max_buckets=4
        ),
        InjectionScenario(
            "low_60pct", -0.60, -0.60, "low", episodes=2, min_buckets=4, max_buckets=4
        ),
    )

    report = evaluate_holdout(
        covered_buckets=covered,
        traffic_by_bucket=traffic,
        holdout_start=start,
        holdout_end=end,
        scenarios=scenarios,
        seed=42,
    )

    ordinary = report["ordinary_week"]
    assert isinstance(ordinary, dict)
    assert ordinary["empty_cell_low_flags"] == 4
    assert ordinary["persistent_flags_total"] == 6
    assert ordinary["anomaly_start_events_europe"] == 2

    results = report["scenarios"]
    assert isinstance(results, list) and len(results) == 2
    for row in results:
        assert row["injected_persistent_buckets"] == 6
        assert row["recall"] == 1.0
        # Because the real hold-out has 6 ordinary persistent flags, strict precision < 1.0!
        assert row["precision"] < 1.0
        assert row["background_adjusted_precision"] == 1.0


def test_evaluate_holdout_from_csvs_matches_in_memory_evaluator(tmp_path: Path) -> None:
    covered, traffic, start, end, _, _ = _synthetic_real_dataset()
    scenarios = (
        InjectionScenario(
            "high_60pct", 0.60, 0.60, "high", episodes=2, min_buckets=4, max_buckets=4
        ),
        InjectionScenario(
            "low_60pct", -0.60, -0.60, "low", episodes=2, min_buckets=4, max_buckets=4
        ),
    )

    coverage_csv = tmp_path / "coverage.csv"
    with coverage_csv.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["bucket", "n_global_snapshots"])
        for b in sorted(covered):
            writer.writerow([b.isoformat(), 10])

    traffic_csv = tmp_path / "traffic.csv"
    with traffic_csv.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["bucket", "h3_r4", "density"])
        for b in sorted(traffic):
            for cell, density in sorted(traffic[b].items()):
                writer.writerow([b.isoformat(), cell, density])

    expected = evaluate_holdout(
        covered_buckets=covered,
        traffic_by_bucket=traffic,
        holdout_start=start,
        holdout_end=end,
        scenarios=scenarios,
        seed=42,
    )
    streamed = evaluate_holdout_from_csvs(
        traffic_csv=traffic_csv,
        coverage_csv=coverage_csv,
        holdout_start=start,
        holdout_end=end,
        scenarios=scenarios,
        seed=42,
    )
    assert streamed == expected
