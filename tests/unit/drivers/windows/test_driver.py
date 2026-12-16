from __future__ import annotations

import time
from pathlib import Path

from aegis.core.clock import FakeClock
from aegis.core.config import RunConfig
from aegis.core.models import Capability, DeviceEventType, Platform
from aegis.drivers.windows.driver import WindowsDriver
from aegis.drivers.windows.types import WindowInfo


def test_preflight_requires_unisolated_consent(tmp_path: Path, monkeypatch):
    import aegis.drivers.windows.driver as module

    monkeypatch.setattr(module.win32, "IS_WINDOWS", True)
    driver = WindowsDriver(RunConfig(), FakeClock(), tmp_path, allow_unisolated=False)
    assert any(c.name == "isolation" and c.severity == "blocker" for c in driver.preflight().checks)
    assert driver.platform is Platform.WINDOWS


def test_preflight_blocks_unrestored_windows_runs(tmp_path: Path):
    old_run = tmp_path / "old-run"
    driver = WindowsDriver(
        RunConfig(), FakeClock(), tmp_path, allow_unisolated=True, unrestored_runs=[old_run]
    )
    check = next(c for c in driver.preflight().checks if c.name == "guard")
    assert not check.ok
    assert check.severity == "blocker"
    assert str(old_run) in check.detail
    assert f"aegis doctor --restore {old_run}" == check.fix_hint


def test_preflight_rejects_unsupported_isolation_modes(tmp_path: Path, monkeypatch):
    import aegis.drivers.windows.driver as module

    monkeypatch.setattr(module.win32, "IS_WINDOWS", True)
    for isolation in ("sandbox", "hyperv", "remote"):
        config = RunConfig.model_validate({"platform": {"windows": {"isolation": isolation}}})
        driver = WindowsDriver(config, FakeClock(), tmp_path, allow_unisolated=True)
        assert driver.preflight().blocked


def test_setup_capabilities_are_conditional(tmp_path: Path):
    driver = WindowsDriver(RunConfig(), FakeClock(), tmp_path, allow_unisolated=True)
    assert Capability.RESET_CLEAR_DATA not in driver.capabilities()
    assert Capability.RESET_REINSTALL not in driver.capabilities()


def test_teardown_before_setup_is_idempotent(tmp_path: Path):
    driver = WindowsDriver(RunConfig(), FakeClock(), tmp_path, allow_unisolated=True)
    driver.teardown()
    driver.teardown()


def test_foreign_window_tree_is_not_read(tmp_path: Path, monkeypatch):
    import aegis.drivers.windows.driver as module

    target = WindowInfo(1, 11, "target.exe", "Target", "target", (0, 0, 100, 100))
    foreign = WindowInfo(2, 22, "other.exe", "Other", "other", (0, 0, 100, 100))

    class Process:
        def pids(self):
            return {11}

        def windows(self):
            return [target]

    class Reader:
        def read_window(self, *args, **kwargs):
            raise AssertionError("yabancı pencerenin ağacı okunmamalı")

    monkeypatch.setattr(module.win32, "foreground_window", lambda: 2)
    monkeypatch.setattr(module.win32, "window_info", lambda hwnd: foreign)
    monkeypatch.setattr(module.win32, "is_hung", lambda hwnd: False)
    monkeypatch.setattr(module.win32, "send_message_timeout_null", lambda hwnd, timeout_ms=5000: True)
    driver = WindowsDriver(RunConfig(), FakeClock(), tmp_path, allow_unisolated=True)
    driver.proc = Process()
    driver.uia = Reader()
    screen = driver.get_screen()
    assert not screen.is_target_app
    assert screen.elements == ()
    events = driver.drain_events()
    assert len(events) == 1
    assert events[0].metadata["other_app"] is True


def test_process_death_and_expected_back_close_are_distinct(tmp_path: Path):
    class StoppedProcess:
        code = 17

        def pids(self):
            return set()

        def exit_code(self):
            return self.code

    driver = WindowsDriver(RunConfig(), FakeClock(), tmp_path, allow_unisolated=True)
    proc = StoppedProcess()
    driver.proc = proc
    events = driver.drain_events()
    assert [e.type for e in events] == [DeviceEventType.EXIT_INFO, DeviceEventType.PROCESS_DIED]
    assert events[1].metadata["source"] == "exit_code"
    assert events[1].metadata["exit_code"] == 17

    driver._death_reported = False
    proc.code = 0
    driver._closed_by_back = time.monotonic()
    assert driver.drain_events() == []
    assert driver.drain_notices() == [{"name": "app_closed_by_back", "exit_code": 0}]


def test_screenshot_without_target_window_is_placeholder(tmp_path: Path) -> None:
    """Uygulama çöktüğünde motor ağaçsız ekranın hash'i için görüntü ister; sürücü hata fırlatmamalı ve
    yabancı pencereyi yakalamamalı."""
    from aegis.drivers.windows.driver import WindowsDriver

    dest = WindowsDriver._placeholder_shot(tmp_path / "shot.png")
    assert dest.read_bytes().startswith(b"\x89PNG")
