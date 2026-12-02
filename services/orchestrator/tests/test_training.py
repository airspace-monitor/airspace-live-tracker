from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from orchestrator.training import (
    _same_holdout_champion_mae,
    evaluate_model_mae_min,
    training_window,
)


def test_training_window_is_the_35_days_before_the_sunday_tick() -> None:
    tick = datetime(2026, 12, 6, 3, 0, tzinfo=UTC)

    assert training_window(tick) == (
        datetime(2026, 11, 1, 0, 0, tzinfo=UTC),
        datetime(2026, 12, 6, 0, 0, tzinfo=UTC),
    )


def test_training_window_normalizes_to_utc_midnight() -> None:
    tick = datetime(2026, 12, 6, 5, 0, tzinfo=UTC)

    assert training_window(tick)[1] == datetime(2026, 12, 6, 0, 0, tzinfo=UTC)


class _StubModel:
    def __init__(self, p50: np.ndarray) -> None:
        self._p50 = p50

    def predict_frame(self, frame: pd.DataFrame) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        return self._p50 - 60.0, self._p50, self._p50 + 60.0


def test_evaluate_model_mae_min_computes_minutes_on_holdout() -> None:
    test_df = pd.DataFrame({"target_seconds": [600.0, 900.0, 1200.0]})
    model = _StubModel(np.array([660.0, 840.0, 1260.0]))  # exact 60 s = 1.0 min error each

    assert evaluate_model_mae_min(model, test_df) == pytest.approx(1.0)  # type: ignore[arg-type]


def test_same_holdout_champion_mae_falls_back_to_local_dir(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    test_df = pd.DataFrame({"target_seconds": [300.0, 600.0]})
    stub = _StubModel(np.array([420.0, 720.0]))  # 120 s = 2.0 min error
    monkeypatch.setattr("orchestrator.training.load_mlflow_champion", lambda *a, **kw: None)
    monkeypatch.setattr(
        "orchestrator.training.load_model", lambda path: stub if path == tmp_path else None
    )

    mae = _same_holdout_champion_mae(
        test_df, tracking_uri="http://mlflow:5000", fallback_dir=tmp_path
    )

    assert mae == pytest.approx(2.0)
