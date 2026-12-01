from datetime import UTC, datetime, timedelta

from ml.anomaly.evaluate import (
    Flag,
    Injection,
    events_per_day,
    precision_recall,
    synthetic_injections,
)


def test_precision_recall_uses_cell_bucket_and_direction() -> None:
    bucket = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
    predicted = [
        Flag(1, bucket, "high"),
        Flag(2, bucket, "high"),
        Flag(3, bucket, "low"),
    ]
    truth = [
        Injection(1, bucket, "high"),
        Injection(2, bucket, "high"),
        Injection(3, bucket, "high"),
    ]

    precision, recall = precision_recall(predicted, truth)

    assert precision == 2 / 3
    assert recall == 2 / 3


def test_empty_predictions_have_zero_scores() -> None:
    assert precision_recall([], []) == (0.0, 0.0)


def test_events_per_day() -> None:
    start = datetime(2026, 12, 1, tzinfo=UTC)
    assert events_per_day([start, start + timedelta(hours=1)], 2) == 1.0


def test_synthetic_injection_covers_each_cell_and_bucket() -> None:
    bucket = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
    rows = synthetic_injections([1, 2], [bucket])

    assert len(rows) == 2
    assert {(row.h3_r4, row.direction) for row in rows} == {(1, "high"), (2, "high")}
