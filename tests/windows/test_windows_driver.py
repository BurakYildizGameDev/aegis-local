from __future__ import annotations

import struct
import subprocess
import sys
import time
import zlib
from contextlib import suppress
from pathlib import Path

import psutil
import pytest

from aegis.core.clock import SystemClock
from aegis.core.config import RunConfig
from aegis.core.models import Action, ActionType, Platform, ResetLevel, ScreenState, TargetSpec
from aegis.drivers.windows.driver import WindowsDriver

pytestmark = [pytest.mark.windows, pytest.mark.skipif(sys.platform != "win32", reason="yalnızca Windows")]


def png_not_black(data: bytes) -> bool:
    width, height = struct.unpack(">II", data[16:24])
    offset, compressed = 8, bytearray()
    while offset < len(data):
        size = struct.unpack(">I", data[offset : offset + 4])[0]
        kind = data[offset + 4 : offset + 8]
        if kind == b"IDAT":
            compressed.extend(data[offset + 8 : offset + 8 + size])
        offset += size + 12
    raw = zlib.decompress(compressed)
    stride = width * 3
    return any(
        max(raw[row * (stride + 1) + 1 : row * (stride + 1) + 1 + stride]) >= 8 for row in range(height)
    )


def launch(target_dir: Path, tmp_path: Path) -> WindowsDriver:
    driver = WindowsDriver(RunConfig(), SystemClock(), tmp_path, allow_unisolated=True)
    driver.setup(
        TargetSpec(artifact_path=target_dir, platform=Platform.WINDOWS, app_id="AegisTargetWin.exe"), None
    )
    driver.launch()
    return driver


def wait_window(driver: WindowsDriver, name: str) -> ScreenState:
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        screen = driver.get_screen()
        if screen.is_target_app and screen.window_name == name:
            return screen
        time.sleep(0.2)
    raise AssertionError(f"{name} penceresi açılmadı")


def test_windows_target_login_reset_and_screenshot(target_dir: Path, tmp_path: Path) -> None:
    driver = launch(target_dir, tmp_path)
    try:
        screen = driver.get_screen()
        assert screen.window_name == "loginForm"
        dump = [(e.locator.class_name, e.locator.resource_id, e.content_desc) for e in screen.elements]
        found = any(e.locator.resource_id == "emailBox" for e in screen.elements)
        assert found, (dump, driver.drain_notices())
        password = next(e for e in screen.elements if e.locator.resource_id == "passwordBox")
        assert password.password
        email = next(e for e in screen.elements if e.locator.resource_id == "emailBox")
        sample = "İğüşöç ĞÜŞÖÇ ı"
        for method in ("value", "keys"):
            action = Action(
                action_id=method,
                type=ActionType.INPUT_TEXT,
                target=email.locator,
                payload=sample,
                params={"input_method": method},
                origin="explorer",
            )
            assert driver.perform(action).text_after == sample
        dest = driver.capture_screenshot(tmp_path / "screen.png")
        image = dest.read_bytes()
        assert image.startswith(b"\x89PNG\r\n\x1a\n")
        assert png_not_black(image)
        for resource_id, value in (("emailBox", "demo@aegis.test"), ("passwordBox", "Aegis-2026")):
            current = driver.get_screen()
            field = next(e for e in current.elements if e.locator.resource_id == resource_id)
            driver.perform(
                Action(
                    action_id=resource_id,
                    type=ActionType.INPUT_TEXT,
                    target=field.locator,
                    payload=value,
                    origin="explorer",
                )
            )
        screen = driver.get_screen()
        login = next(e for e in screen.elements if e.locator.resource_id == "loginButton")
        driver.perform(
            Action(action_id="login", type=ActionType.TAP, target=login.locator, origin="explorer")
        )
        screen = wait_window(driver, "mainForm")
        settings = next(e for e in screen.elements if e.locator.resource_id == "settingsButton")
        driver.perform(
            Action(action_id="settings", type=ActionType.TAP, target=settings.locator, origin="explorer")
        )
        wait_window(driver, "settingsForm")
        driver.perform(Action(action_id="back", type=ActionType.BACK, origin="explorer"))
        wait_window(driver, "mainForm")
        refresh = next(e for e in driver.get_screen().elements if e.locator.resource_id == "refreshButton")
        result = driver.perform(
            Action(
                action_id="rapid",
                type=ActionType.RAPID_TAP,
                target=refresh.locator,
                params={"count": 2, "interval_ms": 50},
                origin="explorer",
            )
        )
        assert result.ok
        assert len(result.achieved["intervals_ms"]) == 1
        scroll = driver.perform(
            Action(
                action_id="scroll", type=ActionType.SCROLL, params={"direction": "down"}, origin="explorer"
            )
        )
        assert scroll.ok
        driver.perform(Action(action_id="background", type=ActionType.BACKGROUND, origin="explorer"))
        driver.perform(Action(action_id="foreground", type=ActionType.FOREGROUND, origin="explorer"))
        driver.reset_app_state(ResetLevel.CLEAR_DATA)
        assert driver.get_screen().window_name == "loginForm"
        driver.reset_app_state(ResetLevel.REINSTALL)
        assert driver.get_screen().window_name == "loginForm"
        driver.reset_app_state(ResetLevel.RESTART)
        assert driver.get_screen().window_name == "loginForm"
        assert driver.capabilities()
    finally:
        driver.teardown()
        assert not (tmp_path / "work" / "app").exists()
        assert driver.proc is not None
        assert not driver.proc.pids()
        assert not driver.proc.windows()


def test_foreign_window_is_never_closed_by_back(target_dir: Path, tmp_path: Path) -> None:
    driver = launch(target_dir, tmp_path)
    before = driver.get_screen()
    button = next(e for e in before.elements if e.clickable)
    python_exe = getattr(sys, "_base_executable", sys.executable)
    foreign = subprocess.Popen(
        [
            python_exe,
            "-c",
            "import ctypes; ctypes.windll.user32.MessageBoxW(0, 'foreign', 'AegisForeignTest', 0)",
        ]
    )
    foreign_window = None
    try:
        from aegis.drivers.windows import win32

        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            foreign_window = next(
                (
                    w
                    for w in win32.enum_top_windows()
                    if w.pid == foreign.pid or w.title == "AegisForeignTest"
                ),
                None,
            )
            if foreign_window is not None:
                break
            time.sleep(0.1)
        assert foreign_window is not None
        tap = driver.perform(
            Action(action_id="tap", type=ActionType.TAP, target=button.locator, origin="explorer")
        )
        assert tap.ok or tap.error_code == "TARGET_NOT_FOREGROUND"
        win32.activate(foreign_window.hwnd)
        result = driver.perform(Action(action_id="back", type=ActionType.BACK, origin="explorer"))
        assert result.error_code in {None, "TARGET_NOT_FOREGROUND"}
        assert win32.window_info(foreign_window.hwnd) is not None
        assert psutil.pid_exists(foreign_window.pid)
    finally:
        driver.teardown()
        if foreign_window is not None:
            with suppress(psutil.Error):
                psutil.Process(foreign_window.pid).terminate()
        foreign.terminate()
        with suppress(subprocess.TimeoutExpired):
            foreign.wait(timeout=5)


def test_offscreen_button_never_clicks_the_taskbar(target_dir: Path, tmp_path: Path) -> None:
    """(W10) Pencere ekranın altına taşınca düğmeye tıklama görev çubuğuna düşüyordu: tıklama reddedilir,
    hedef pencere ekrana sığdırılır, sonraki okumada düğme çalışır."""
    from aegis.drivers.windows import win32
    from aegis.drivers.windows.input import OUTSIDE_TARGET

    driver = launch(target_dir, tmp_path)
    try:
        hwnd = driver.proc.windows()[0].hwnd
        button = next(e for e in driver.get_screen().elements if e.locator.resource_id == "loginButton")
        info = win32.window_info(hwnd)
        assert info is not None
        _, vy, _, vh = win32.virtual_screen()
        top = info.rect[1] + (vy + vh + 40 - button.bounds.y1)  # düğme tümüyle ekranın altında
        win32._user().SetWindowPos(hwnd, None, info.rect[0], top, 0, 0, 0x0001 | 0x0004 | 0x0010)
        time.sleep(0.5)
        driver.get_screen()
        tap = Action(action_id="tap", type=ActionType.TAP, target=button.locator, origin="explorer")
        refused = driver.perform(tap)
        assert refused.error_code == OUTSIDE_TARGET, refused
        assert win32.root_owner(win32.foreground_window()) == win32.root_owner(hwnd)
        time.sleep(0.5)
        driver.get_screen()
        done = driver.perform(tap)
        assert done.ok, done
        time.sleep(1)
        assert driver.get_screen().is_target_app
    finally:
        driver.teardown()


def test_covered_foreground_window_is_raised_before_tap(target_dir: Path, tmp_path: Path) -> None:
    """(W9b, ADR 0048) Hedef ön planda sayılırken başka uygulama onu örtüyor (Joplin + Paint): araç hedefi
    üste alıp tıklar, yabancı pencereye tıklamaz."""
    import ctypes

    from aegis.drivers.windows import win32
    from aegis.drivers.windows.input import point_on_target

    driver = launch(target_dir, tmp_path)
    foreign = None
    try:
        screen = driver.get_screen()
        button = next(e for e in screen.elements if e.clickable)
        x, y = button.bounds.center
        code = "import ctypes; ctypes.windll.user32.MessageBoxW(0, 'foreign', 'AegisCoverTest', 0)"
        foreign = subprocess.Popen([getattr(sys, "_base_executable", sys.executable), "-c", code])
        cover = None
        deadline = time.monotonic() + 10
        while cover is None and time.monotonic() < deadline:
            cover = next((w for w in win32.enum_top_windows() if w.title == "AegisCoverTest"), None)
            time.sleep(0.1)
        assert cover is not None
        target = driver.proc.windows()[0].hwnd
        assert win32.activate(target)
        for order in (-1, -2):  # TOPMOST → NOTOPMOST, NOACTIVATE: üstte ama ön planda değil
            win32._user().SetWindowPos(cover.hwnd, ctypes.c_void_p(order), x - 150, y - 80, 300, 160, 0x0010)
        time.sleep(0.3)
        assert win32.root_owner(win32.foreground_window()) == win32.root_owner(target)
        assert not point_on_target(x, y, set(driver.proc.pids()))
        tap = driver.perform(
            Action(action_id="tap", type=ActionType.TAP, target=button.locator, origin="explorer")
        )
        assert tap.ok, tap
        assert win32.window_info(cover.hwnd) is not None
    finally:
        driver.teardown()
        if foreign is not None:
            foreign.terminate()
            with suppress(subprocess.TimeoutExpired):
                foreign.wait(timeout=5)
