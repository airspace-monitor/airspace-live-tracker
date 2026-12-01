from ml.anomaly.synthetic_eval import BaselineSample, evaluate_synthetic


def test_synthetic_eval_returns_bounded_rates() -> None:
    rows = [
        BaselineSample(1, 5.0, 0.5),
        BaselineSample(2, 8.0, 1.0),
        BaselineSample(3, 0.0, 0.0),
    ]

    result = evaluate_synthetic(rows, seed=1)

    assert 0 <= result["precision"] <= 1
    assert 0 <= result["recall"] <= 1
    assert result["n_baselines"] == 3
    assert result["persistent_flags_per_day"] >= 0


def test_synthetic_eval_rejects_an_empty_sample() -> None:
    try:
        evaluate_synthetic([])
    except ValueError as exc:
        assert "baseline" in str(exc)
    else:
        raise AssertionError("expected ValueError")
