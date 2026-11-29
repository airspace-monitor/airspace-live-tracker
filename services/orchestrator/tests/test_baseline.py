from datetime import UTC, datetime

import pytest

from orchestrator.baseline import robust_stats, window_for_tick


def test_missing_buckets_count_as_zero_density() -> None:
    # 4 busy buckets out of 12 counted ones: the median is 0, not the busy value.
    assert robust_stats([2.0, 2.0, 2.0, 2.0], 12) == (0.0, 0.0)


def test_median_and_mad_of_a_full_set() -> None:
    values = [1.0] * 4 + [2.0] * 4 + [3.0] * 3
    assert robust_stats(values, 12) == (2.0, 1.0)  # with one zero: 0,1,1,1,1,2,2,2,2,3,3,3


def test_mad_is_the_median_absolute_deviation() -> None:
    median, mad = robust_stats([1.0, 2.0, 3.0, 4.0, 100.0], 5)
    assert median == 3.0
    assert mad == 1.0  # deviations 2, 1, 0, 1, 97


def test_no_padding_when_every_bucket_had_traffic() -> None:
    assert robust_stats([0.5, 1.5], 2) == pytest.approx((1.0, 0.5))


def test_the_window_is_the_28_utc_days_before_the_tick() -> None:
    assert window_for_tick(datetime(2026, 11, 30, 2, 0, tzinfo=UTC)) == (
        datetime(2026, 11, 2, tzinfo=UTC),
        datetime(2026, 11, 30, tzinfo=UTC),
    )
