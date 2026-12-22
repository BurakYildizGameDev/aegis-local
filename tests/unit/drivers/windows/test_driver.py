from __future__ import annotations

import time
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import psutil
import pytest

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


@pytest.mark.parametrize(
    ("returns", "other_visible"),
    [(False, False), (True, False), (False, True)],
    ids=["gizli-kaliyor", "yeniden-gorunuyor", "diyalog-aciliyor"],
)
def test_hidden_foreground_window_is_not_a_target_screen(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, returns: bool, other_visible: bool
) -> None:
    """(W9b, Joplin) Kapatılan pencere gizlenip süreç yaşarken hedef ekranda sayılmaz; geçiş anı beklenir.
    Ana pencere görünürken gizli pencere açılmakta olan diyalogdur (Notepad++ Yazdır): hedef sayılır."""
    import aegis.drivers.windows.driver as module

    shown = WindowInfo(1, 11, "target.exe", "Target", "target", (0, 0, 100, 100))
    hidden = replace(shown, visible=False)
    answers = [hidden, hidden, shown] if returns else [hidden]

    class Process:
        def pids(self) -> set[int]:
            return {11}

        def windows(self) -> list[WindowInfo]:
            return [replace(shown, hwnd=5)] if other_visible else []

    class Read(Exception):
        pass

    class Reader:
        def read_window(self, *args: object, **kwargs: object) -> None:
            raise Read

    monkeypatch.setattr(module.win32, "foreground_window", lambda: 1)
    monkeypatch.setattr(
        module.win32, "window_info", lambda hwnd: answers.pop(0) if len(answers) > 1 else answers[0]
    )
    driver = WindowsDriver(RunConfig(), FakeClock(), tmp_path, allow_unisolated=True)
    driver.proc = Process()  # type: ignore[assignment]
    driver.uia = Reader()  # type: ignore[assignment]
    if returns or other_visible:
        with pytest.raises(Read):
            driver.get_screen()
        return
    screen = driver.get_screen()
    assert not screen.is_target_app
    assert screen.foreground_app == ""
    assert driver.drain_notices() == [{"name": "target_window_hidden", "window": "Target"}]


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


def test_capabilities_include_handle_metrics(tmp_path: Path) -> None:
    driver = WindowsDriver(RunConfig(), FakeClock(), tmp_path, allow_unisolated=True)
    assert Capability.HANDLE_METRICS in driver.capabilities()


def test_collect_telemetry_sums_handles_and_gui_resources(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import aegis.drivers.windows.driver as module

    target = WindowInfo(1, 10, "target.exe", "Target", "target", (0, 0, 100, 100))

    class FakeFamily:
        _popen = SimpleNamespace(pid=10)

        def pids(self) -> set[int]:
            return {10, 20, 30, 40}

    class FakeProcess:
        def __init__(self, pid: int) -> None:
            if pid == 30:
                raise psutil.NoSuchProcess(pid)
            self._pid = pid

        def memory_info(self) -> Any:
            if self._pid == 10:
                return SimpleNamespace(private=2048 * 1024, rss=4096 * 1024)
            if self._pid == 20:
                return SimpleNamespace(private=1024 * 1024, rss=2048 * 1024)
            return SimpleNamespace(private=512 * 1024, rss=1024 * 1024)

        def num_threads(self) -> int:
            return {10: 4, 20: 2, 40: 1}[self._pid]

        def cpu_times(self) -> tuple[float, float]:
            return (1.0, 0.5) if self._pid == 10 else (0.2, 0.3)

        def num_handles(self) -> int:
            if self._pid == 40:
                raise psutil.AccessDenied(self._pid)
            return {10: 300, 20: 150}[self._pid]

    gui_by_pid: dict[int, tuple[int, int] | None] = {10: (80, 30), 20: (40, 20)}

    monkeypatch.setattr(module.psutil, "Process", FakeProcess)
    monkeypatch.setattr(module.win32, "gui_resources", lambda pid: gui_by_pid.get(pid))
    monkeypatch.setattr(module.win32, "foreground_window", lambda: 1)
    monkeypatch.setattr(module.win32, "window_info", lambda hwnd: target)

    driver = WindowsDriver(RunConfig(), FakeClock(), tmp_path, allow_unisolated=True)
    driver.proc = FakeFamily()  # type: ignore[assignment]
    snap = driver.collect_telemetry()

    assert snap.process_alive is True
    assert snap.pid == 10
    assert snap.in_foreground is True
    assert snap.memory_kb == 3072
    assert snap.metrics == {
        "rss_kb": 6144.0,
        "threads": 6.0,
        "processes": 2.0,
        "handles": 450.0,
        "gdi_objects": 120.0,
        "user_objects": 50.0,
    }

    # gui_resources None dönen süreç atlanır ama diğer sayaçlar yine toplanır.
    gui_by_pid[20] = None
    snap2 = driver.collect_telemetry()
    assert snap2.metrics["handles"] == 450.0
    assert snap2.metrics["gdi_objects"] == 80.0
    assert snap2.metrics["user_objects"] == 30.0
