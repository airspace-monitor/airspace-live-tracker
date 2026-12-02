from contextlib import nullcontext
from datetime import UTC, datetime
from statistics import median

import h3
import pytest

from orchestrator.anomalies import (
    Baseline,
    Flagged,
    _cold_start,
    bucket_for_tick,
    cluster_cells,
    robust_z,
    score_bucket,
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


class _FakeCursor:
    def __init__(self, rows: list[tuple[object, ...]] | None = None, rowcount: int = 1) -> None:
        self._rows = rows or []
        self.rowcount = rowcount

    def fetchone(self) -> tuple[object, ...] | None:
        return self._rows[0] if self._rows else None

    def fetchall(self) -> list[tuple[object, ...]]:
        return list(self._rows)

    def __iter__(self):
        return iter(self._rows)


class _FakeConn:
    def __init__(
        self,
        *,
        coverage: int = 10,
        observed: list[tuple[int, float]] | None = None,
        baselines: list[tuple[int, float, float, int]] | None = None,
        cold_rows: list[tuple[int, int, float]] | None = None,
        previous: list[tuple[int, str, bool, float]] | None = None,
    ) -> None:
        self.coverage = coverage
        self.observed = observed or []
        self.baselines = baselines or []
        self.cold_rows = cold_rows or []
        self.previous = previous or []
        self.inserted_anomalies: list[tuple[object, ...]] = []
        self.inserted_events: list[tuple[object, ...]] = []
        self.deleted_buckets: list[datetime] = []

    def transaction(self):
        return nullcontext()

    def execute(self, sql: str, params: object = None) -> _FakeCursor:
        if "FROM agg.coverage_15m WHERE bucket" in sql:
            return _FakeCursor([(self.coverage,)])
        if "FROM agg.traffic_h3_15m t" in sql:
            return _FakeCursor(self.observed)
        if "FROM agg.baseline_h3_how" in sql:
            return _FakeCursor(self.baselines)
        if "CROSS JOIN buckets b" in sql:
            return _FakeCursor(self.cold_rows)
        if sql.startswith("DELETE FROM ml.anomalies"):
            assert isinstance(params, tuple)
            self.deleted_buckets.append(params[0])
            return _FakeCursor()
        if "FROM ml.anomalies WHERE bucket" in sql:
            return _FakeCursor(self.previous)
        if "INSERT INTO ml.anomalies" in sql:
            assert isinstance(params, tuple)
            self.inserted_anomalies.append(params)
            return _FakeCursor()
        if "INSERT INTO core.events" in sql:
            assert isinstance(params, tuple)
            self.inserted_events.append(params)
            return _FakeCursor(rowcount=1)
        raise AssertionError(f"unexpected SQL: {sql}")


def test_cold_start_separates_weekdays_and_weekends() -> None:
    cell = h3.str_to_int(h3.latlng_to_cell(48.0, 16.0, 4))
    conn = _FakeConn(
        cold_rows=[
            (cell, 1, 10.0),  # Monday
            (cell, 2, 12.0),  # Tuesday
            (cell, 6, 2.0),  # Saturday
            (cell, 7, 4.0),  # Sunday
        ]
    )

    weekday_bucket = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)  # Wednesday
    weekend_bucket = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)  # Saturday

    weekday_result = _cold_start(conn, weekday_bucket, [cell])  # type: ignore[arg-type]
    weekend_result = _cold_start(conn, weekend_bucket, [cell])  # type: ignore[arg-type]

    assert weekday_result[cell].median == pytest.approx(11.0)
    assert weekend_result[cell].median == pytest.approx(3.0)


def test_score_bucket_flags_empty_baseline_cell_as_low() -> None:
    vienna = h3.str_to_int(h3.latlng_to_cell(48.11, 16.57, 4))
    conn = _FakeConn(
        coverage=10,
        observed=[],  # completely empty in this bucket (D18 -> density 0.0)
        baselines=[(vienna, 6.0, 0.5, 4)],
        previous=[(vienna, "low", False, -7.5)],
    )
    bucket = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)

    n_flagged, n_events = score_bucket(conn, bucket)  # type: ignore[arg-type]

    assert n_flagged == 1
    assert n_events == 1
    assert conn.deleted_buckets == [bucket]
    row = conn.inserted_anomalies[0]
    assert row[1] == vienna
    assert row[2] == 0.0  # observed
    assert row[3] == 6.0  # expected
    assert row[5] == "low"
    assert row[6] is True  # persistent
    assert conn.inserted_events[0][2] == "anomaly_start"
    assert "may be a receiver coverage gap" in str(conn.inserted_events[0][7])
