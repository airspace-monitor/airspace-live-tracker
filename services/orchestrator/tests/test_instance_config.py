"""The shipped Dagster instance config is valid and keeps run monitoring on."""

from pathlib import Path

import pytest
from dagster._core.instance.config import dagster_instance_config

DAGSTER_HOME = Path(__file__).parents[1] / "dagster_home"


def test_instance_config_is_valid_and_fails_dead_runs(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DAGSTER_DB_PASSWORD", "unused")
    config, _ = dagster_instance_config(str(DAGSTER_HOME))

    monitoring = config["run_monitoring"]
    assert monitoring["enabled"] is True
    # A dead run must not hold a slot for long: two of them blocked every job on 2026-12-02.
    assert monitoring["max_runtime_seconds"] <= 6 * 3600
    assert config["concurrency"]["runs"]["max_concurrent_runs"] == 2
