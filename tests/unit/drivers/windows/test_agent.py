from __future__ import annotations

from pathlib import Path

from aegis.core.clock import FakeClock
from aegis.core.config import RunConfig
from aegis.core.models import Platform
from aegis.drivers.windows.agent import WindowsDriverFactory
from aegis.drivers.windows.driver import WindowsDriver


def test_windows_driver_factory_creates_run_dir_and_passes_allow_unisolated(tmp_path: Path) -> None:
    clock = FakeClock()
    work_dir = tmp_path / "runs"
    old_run = work_dir / "old-run"
    old_run.mkdir(parents=True)
    (old_run / "windows_state_guard.json").write_text(
        '{"entries": [{"seq": 1}], "restored": false}', encoding="utf-8"
    )
    factory_true = WindowsDriverFactory(work_dir, clock, allow_unisolated=True)
    assert factory_true.platform is Platform.WINDOWS

    driver = factory_true(RunConfig(), master_seed=42, run_id="run-123", artifact=None)
    assert isinstance(driver, WindowsDriver)
    assert driver.allow_unisolated is True
    assert driver.unrestored_runs == (old_run,)
    assert (tmp_path / "runs" / "run-123").is_dir()

    factory_false = WindowsDriverFactory(tmp_path / "runs", clock, allow_unisolated=False)
    driver_blocked = factory_false(RunConfig(), master_seed=7, run_id="run-456")
    assert driver_blocked.allow_unisolated is False
    assert (tmp_path / "runs" / "run-456").is_dir()

    factory_true.close()
    factory_false.close()
