import time

import pytest

from orchestrator.job_runs import CodeCarbonMeter, gco2e


def test_gco2e_is_energy_times_intensity() -> None:
    assert gco2e(0.002, 300.0) == pytest.approx(0.6)
    assert gco2e(None, 300.0) is None
    assert gco2e(0.002, None) is None


def test_codecarbon_meter_measures_a_busy_loop() -> None:
    meter = CodeCarbonMeter(watts_per_core=3.125)
    meter.start()
    end = time.monotonic() + 1.5
    while time.monotonic() < end:
        sum(range(10_000))
    energy = meter.stop()
    assert energy is not None
    assert 0 < energy < 0.001  # a few W for 1.5 s is ~1e-6 kWh


def test_a_meter_that_never_started_reports_nothing() -> None:
    assert CodeCarbonMeter(watts_per_core=3.125).stop() is None
