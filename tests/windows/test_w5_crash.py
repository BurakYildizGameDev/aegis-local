from __future__ import annotations

import os
import sys
import time
from pathlib import Path

import pytest

from aegis.core.clock import SystemClock
from aegis.core.config import RunConfig
from aegis.core.models import (
    Action,
    ActionType,
    DeviceEvent,
    DeviceEventType,
    ElementType,
    Platform,
    ScreenState,
    TargetSpec,
    UIElement,
)
from aegis.drivers.windows.driver import WindowsDriver

pytestmark = [pytest.mark.windows, pytest.mark.skipif(sys.platform != "win32", reason="yalnızca Windows")]


@pytest.fixture
def fixed_target_dir() -> Path:
    value = os.environ.get("AEGIS_WIN_TARGET_FIXED")
    if not value or not Path(value).is_dir():
        pytest.skip("AEGIS_WIN_TARGET_FIXED taşınabilir uygulama klasörü gerekli")
    return Path(value)


@pytest.fixture
def native_target_dir() -> Path:
    value = os.environ.get("AEGIS_WIN_NATIVE")
    if not value or not Path(value).is_dir():
        pytest.skip("AEGIS_WIN_NATIVE derleme klasörü gerekli")
    return Path(value)


def _launch(artifact: Path, tmp_path: Path, app_id: str | None = "AegisTargetWin.exe") -> WindowsDriver:
    driver = WindowsDriver(RunConfig(), SystemClock(), tmp_path, allow_unisolated=True)
    driver.setup(TargetSpec(artifact_path=artifact, platform=Platform.WINDOWS, app_id=app_id), None)
    driver.launch()
    return driver


def _wait_window(driver: WindowsDriver, name: str, timeout_s: float = 15.0) -> ScreenState:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        screen = driver.get_screen()
        if screen.is_target_app and screen.window_name == name:
            return screen
        time.sleep(0.2)
    raise AssertionError(f"{name} penceresi {timeout_s:.0f} sn içinde açılmadı")


def _find_el(screen: ScreenState, resource_id: str) -> UIElement:
    found = next((e for e in screen.elements if e.locator.resource_id == resource_id), None)
    if found is None:
        dump = [(e.locator.resource_id, e.content_desc, e.text) for e in screen.elements]
        raise AssertionError(f"{resource_id!r} öğesi bulunamadı: {dump}")
    return found


def _tap(driver: WindowsDriver, screen: ScreenState, resource_id: str) -> None:
    el = _find_el(screen, resource_id)
    res = driver.perform(
        Action(action_id=f"tap-{resource_id}", type=ActionType.TAP, target=el.locator, origin="explorer")
    )
    assert res.ok, res


def _input_text(driver: WindowsDriver, screen: ScreenState, resource_id: str, value: str) -> None:
    el = _find_el(screen, resource_id)
    res = driver.perform(
        Action(
            action_id=f"input-{resource_id}",
            type=ActionType.INPUT_TEXT,
            target=el.locator,
            payload=value,
            origin="explorer",
        )
    )
    assert res.ok, res


def _login(driver: WindowsDriver) -> ScreenState:
    deadline = time.monotonic() + 15.0
    screen: ScreenState | None = None
    while time.monotonic() < deadline:
        screen = driver.get_screen()
        if screen.is_target_app and screen.window_name in {"loginForm", "mainForm"}:
            break
        time.sleep(0.2)
    assert screen is not None
    assert screen.is_target_app
    if screen.window_name == "mainForm":
        return screen
    _input_text(driver, screen, "emailBox", "demo@aegis.test")
    screen = driver.get_screen()
    _input_text(driver, screen, "passwordBox", "Aegis-2026")
    screen = driver.get_screen()
    _tap(driver, screen, "loginButton")
    return _wait_window(driver, "mainForm")


def _poll_events(
    driver: WindowsDriver,
    wanted: set[DeviceEventType],
    timeout_s: float = 15.0,
) -> list[DeviceEvent]:
    collected: list[DeviceEvent] = []
    seen_types: set[DeviceEventType] = set()
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        batch = driver.drain_events()
        if batch:
            collected.extend(batch)
            seen_types.update(ev.type for ev in batch)
            if wanted <= seen_types:
                return collected
        time.sleep(0.25)
    raise AssertionError(f"Beklenen olaylar gelmedi: eksik={sorted(wanted - seen_types)}, gelen={collected}")


def _dismiss_dialog(driver: WindowsDriver, expected_window: str, timeout_s: float = 10.0) -> ScreenState:
    time.sleep(0.3)
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        screen = driver.get_screen()
        if screen.is_target_app and screen.window_name == expected_window:
            return screen
        ok_btn = next(
            (
                e
                for e in screen.elements
                if e.element_type is ElementType.BUTTON
                and (e.content_desc or e.text or "").strip().casefold() in {"tamam", "ok"}
            ),
            None,
        )
        if ok_btn is not None:
            driver.perform(
                Action(action_id="ok-btn", type=ActionType.TAP, target=ok_btn.locator, origin="explorer")
            )
        else:
            driver.perform(
                Action(action_id="ok-key", type=ActionType.KEY, params={"key": "enter"}, origin="explorer")
            )
        time.sleep(0.3)
    return _wait_window(driver, expected_window, timeout_s=3.0)


def test_wt01_managed_crash_long_title(target_dir: Path, tmp_path: Path) -> None:
    driver = _launch(target_dir, tmp_path)
    try:
        main = _login(driver)
        _tap(driver, main, "newNoteButton")
        editor = _wait_window(driver, "editorForm")
        _input_text(driver, editor, "titleBox", "A" * 5001)
        editor = driver.get_screen()
        _tap(driver, editor, "saveButton")

        events = _poll_events(driver, {DeviceEventType.EXIT_INFO, DeviceEventType.CRASH_MANAGED})
        exit_ev = next(ev for ev in events if ev.type is DeviceEventType.EXIT_INFO)
        crash_ev = next(ev for ev in events if ev.type is DeviceEventType.CRASH_MANAGED)
        assert exit_ev.metadata["exit_code_hex"] == "0xE0434352"
        assert crash_ev.metadata["exit_code_hex"] == "0xE0434352"
        assert "title too long" in crash_ev.raw.lower(), crash_ev.raw
    finally:
        driver.teardown()


def test_wt02_native_crash_boom(target_dir: Path, tmp_path: Path) -> None:
    driver = _launch(target_dir, tmp_path)
    try:
        main = _login(driver)
        _tap(driver, main, "nativeButton")
        native_form = _wait_window(driver, "nativeForm")
        _input_text(driver, native_form, "nativeInput", "boom")
        native_form = driver.get_screen()
        _tap(driver, native_form, "nativeRunButton")

        events = _poll_events(driver, {DeviceEventType.EXIT_INFO, DeviceEventType.CRASH_NATIVE})
        exit_ev = next(ev for ev in events if ev.type is DeviceEventType.EXIT_INFO)
        crash_ev = next(ev for ev in events if ev.type is DeviceEventType.CRASH_NATIVE)
        assert exit_ev.metadata["exit_code_hex"] == "0xC0000005"
        assert crash_ev.metadata["exit_code_hex"] == "0xC0000005"
        assert "0xC0000005" in crash_ev.raw
        assert "0xC0000005" in crash_ev.summary
    finally:
        driver.teardown()


def test_wt03_hang_anr(target_dir: Path, tmp_path: Path) -> None:
    driver = _launch(target_dir, tmp_path)
    try:
        main = _login(driver)
        driver.drain_events()
        _tap(driver, main, "heavyButton")
        time.sleep(0.5)

        anrs: list[DeviceEvent] = []
        deadline = time.monotonic() + 12.0
        while time.monotonic() < deadline:
            batch = [ev for ev in driver.drain_events() if ev.type is DeviceEventType.ANR]
            if batch:
                anrs.extend(batch)
                break
            time.sleep(0.5)
        assert len(anrs) == 1
        assert float(anrs[0].metadata["duration_s"]) >= 5.0

        again = [ev for ev in driver.drain_events() if ev.type is DeviceEventType.ANR]
        assert again == []
    finally:
        driver.teardown()


def test_fixed_build_produces_no_crash_or_anr(fixed_target_dir: Path, tmp_path: Path) -> None:
    driver = _launch(fixed_target_dir, tmp_path)
    try:
        main = _login(driver)
        driver.drain_events()

        # WT01 (fixed): modal uyarı sonrası editörü kapat.
        _tap(driver, main, "newNoteButton")
        editor = _wait_window(driver, "editorForm")
        _input_text(driver, editor, "titleBox", "A" * 5001)
        editor = driver.get_screen()
        _tap(driver, editor, "saveButton")
        editor = _dismiss_dialog(driver, "editorForm")
        _tap(driver, editor, "cancelButton")
        main = _wait_window(driver, "mainForm")

        # WT02 (fixed): native ekranda boom girdisi uyarı gösterir, çökmez.
        _tap(driver, main, "nativeButton")
        native_form = _wait_window(driver, "nativeForm")
        _input_text(driver, native_form, "nativeInput", "boom")
        native_form = driver.get_screen()
        _tap(driver, native_form, "nativeRunButton")
        _dismiss_dialog(driver, "nativeForm")
        driver.perform(Action(action_id="close-native", type=ActionType.BACK, origin="explorer"))
        main = _wait_window(driver, "mainForm")

        # WT03 (fixed): anında MessageBox döner, donmaz.
        _tap(driver, main, "heavyButton")
        _dismiss_dialog(driver, "mainForm")

        events = driver.drain_events()
        bad_types = {
            DeviceEventType.CRASH_MANAGED,
            DeviceEventType.CRASH_NATIVE,
            DeviceEventType.ANR,
            DeviceEventType.PROCESS_DIED,
        }
        assert [ev for ev in events if ev.type in bad_types] == []
        assert driver.collect_telemetry().process_alive
    finally:
        driver.teardown()


def test_wn01_native_target_crash(native_target_dir: Path, tmp_path: Path) -> None:
    driver = _launch(native_target_dir, tmp_path, app_id="AegisTargetNative.exe")
    try:
        deadline = time.monotonic() + 15.0
        screen: ScreenState | None = None
        while time.monotonic() < deadline:
            current = driver.get_screen()
            if current.is_target_app and current.elements:
                screen = current
                break
            time.sleep(0.2)
        assert screen is not None
        assert screen.is_target_app

        edit = next(
            (e for e in screen.elements if e.locator.resource_id == "101"),
            next((e for e in screen.elements if e.element_type is ElementType.INPUT), None),
        )
        assert edit is not None, screen.elements
        input_res = driver.perform(
            Action(
                action_id="native-input",
                type=ActionType.INPUT_TEXT,
                target=edit.locator,
                payload="A" * 100,
                origin="explorer",
            )
        )
        assert input_res.ok, input_res

        screen = driver.get_screen()
        btn = next(
            (e for e in screen.elements if e.locator.resource_id == "103"),
            next(
                (
                    e
                    for e in screen.elements
                    if e.element_type is ElementType.BUTTON
                    and "tampon" in (e.content_desc or e.text or "").casefold()
                ),
                None,
            ),
        )
        assert btn is not None, screen.elements
        tap_res = driver.perform(
            Action(action_id="native-buffer", type=ActionType.TAP, target=btn.locator, origin="explorer")
        )
        assert tap_res.ok, tap_res

        events = _poll_events(driver, {DeviceEventType.EXIT_INFO, DeviceEventType.CRASH_NATIVE})
        exit_ev = next(ev for ev in events if ev.type is DeviceEventType.EXIT_INFO)
        crash_ev = next(ev for ev in events if ev.type is DeviceEventType.CRASH_NATIVE)
        assert exit_ev.metadata["exit_code_hex"] == "0xC0000409"
        assert crash_ev.metadata["exit_code_hex"] == "0xC0000409"
    finally:
        driver.teardown()
