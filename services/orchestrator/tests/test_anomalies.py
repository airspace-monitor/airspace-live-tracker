from datetime import UTC, datetime
from statistics import median

import h3
import pytest

from orchestrator.anomalies import (
    Baseline,
    Flagged,
    bucket_for_tick,
    cluster_cells,
    robust_z,
    should_flag,
)


def test_robust_z_uses_scaled_mad_and_smoothing() -> None:
    assert robust_z(3.4, 2.0, 1.0) == pytest.approx(0.9135, rel=1e-3)
    assert robust_z(1.0, 1.0, 0.0) == 0


def test_flag_needs_z_and_magnitude() -> None:
    assert should_flag(10.0, 2.0, 4.0)
    assert not should_flag(1.9, 1.0, 4.0)
    assert not should_flag(10.0, 2.0, 2.9)


def test_cluster_groups_same_direction_h3_neighbours() -> None:
    origin = h3.latlng_to_cell(48.0, 16.0, 4)
    neighbour = h3.grid_disk(origin, 1)[1]
    far = h3.latlng_to_cell(40.0, -3.0, 4)
    flags = [
        Flagged(h3.str_to_int(origin), 10, 2, 4.2, "high", True, "hour_of_week"),
        Flagged(h3.str_to_int(neighbour), 9, 2, 3.8, "high", True, "hour_of_week"),
        Flagged(h3.str_to_int(far), 8, 2, 3.5, "low", True, "hour_of_week"),
    ]

    clusters = cluster_cells(flags)

    assert len(clusters) == 2
    assert {cluster.direction for cluster in clusters} == {"high", "low"}
    high = next(cluster for cluster in clusters if cluster.direction == "high")
    assert len(high.cells) == 2


def test_cluster_ignores_non_persistent_cells() -> None:
    cell = h3.latlng_to_cell(48.0, 16.0, 4)
    flags = [Flagged(h3.str_to_int(cell), 10, 2, 4.2, "high", False, "cold_start")]

    assert cluster_cells(flags) == []


def test_bucket_for_tick_is_the_previous_15_minute_bucket() -> None:
    tick = datetime(2026, 12, 1, 12, 17, tzinfo=UTC)

    assert bucket_for_tick(tick) == datetime(2026, 12, 1, 12, 0, tzinfo=UTC)


def test_cold_start_median_is_the_median_of_the_sample() -> None:
    from orchestrator.anomalies import cold_start_baselines

    cell = h3.str_to_int(h3.latlng_to_cell(48.0, 16.0, 4))
    baseline = cold_start_baselines({cell: [1.0, 2.0, 3.0]}, datetime(2026, 12, 1, tzinfo=UTC))[
        cell
    ]

    assert isinstance(baseline, Baseline)
    assert baseline.median == median([1.0, 2.0, 3.0])
    assert baseline.kind == "cold_start"
