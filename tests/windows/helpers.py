"""Windows GitHub testlerinin ortak yardımcıları (gerçek masaüstü; yalnızca `-m windows`)."""

from __future__ import annotations

import time
from pathlib import Path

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

TEST_EMAIL = "demo@aegis.test"
TEST_PASSWORD = "Aegis-2026"


def launch(
    artifact: Path, tmp_path: Path, app_id: str | None = "AegisTargetWin.exe", config: RunConfig | None = None
) -> WindowsDriver:
    driver = WindowsDriver(config or RunConfig(), SystemClock(), tmp_path, allow_unisolated=True)
    driver.setup(TargetSpec(artifact_path=artifact, platform=Platform.WINDOWS, app_id=app_id), None)
    driver.launch()
    return driver


def wait_window(driver: WindowsDriver, name: str, timeout_s: float = 15.0) -> ScreenState:
    """Runner penceresi (ölçüldü: ARM'de WindowsTerminal) öne geçip kalırsa motorun kurtarmada yaptığı
    gibi hedef öne alınır; yoksa açık pencere hiç görülmez."""
    deadline = time.monotonic() + timeout_s
    foreign_since: float | None = None
    while time.monotonic() < deadline:
        screen = driver.get_screen()
        if screen.is_target_app and screen.window_name == name:
            return screen
        now = time.monotonic()
        if screen.is_target_app:
            foreign_since = None
        elif foreign_since is None:
            foreign_since = now
        elif now - foreign_since >= 2.0:
            print(f"yabancı pencere önde ({screen.foreground_app}); hedef öne alınıyor")
            driver.perform(Action(action_id="recover", type=ActionType.FOREGROUND, origin="recovery"))
            foreign_since = None
        time.sleep(0.2)
    raise AssertionError(f"{name} penceresi {timeout_s:.0f} sn içinde açılmadı")


def find_el(screen: ScreenState, resource_id: str) -> UIElement:
    found = next((e for e in screen.elements if e.locator.resource_id == resource_id), None)
    if found is None:
        dump = [(e.locator.resource_id, e.content_desc, e.text) for e in screen.elements]
        raise AssertionError(f"{resource_id!r} öğesi bulunamadı: {dump}")
    return found


def tap(driver: WindowsDriver, screen: ScreenState, resource_id: str) -> None:
    el = find_el(screen, resource_id)
    res = driver.perform(
        Action(action_id=f"tap-{resource_id}", type=ActionType.TAP, target=el.locator, origin="explorer")
    )
    assert res.ok, res


def input_text(driver: WindowsDriver, screen: ScreenState, resource_id: str, value: str) -> None:
    el = find_el(screen, resource_id)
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


def login(driver: WindowsDriver) -> ScreenState:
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
    input_text(driver, screen, "emailBox", TEST_EMAIL)
    screen = driver.get_screen()
    input_text(driver, screen, "passwordBox", TEST_PASSWORD)
    screen = driver.get_screen()
    tap(driver, screen, "loginButton")
    return wait_window(driver, "mainForm")


def poll_events(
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
    proc = getattr(driver, "proc", None)
    try:
        pids = sorted(proc.pids()) if proc is not None else []
    except Exception as exc:
        pids = [f"okunamadı: {type(exc).__name__}: {exc}"]
    try:
        target_alive = proc.alive() if proc is not None else None
    except Exception as exc:
        target_alive = f"okunamadı: {type(exc).__name__}: {exc}"
    raise AssertionError(
        f"Beklenen olaylar gelmedi: eksik={sorted(wanted - seen_types)}, gelen={collected}, "
        f"izlenen_pidler={pids}, hedef_canli={target_alive}"
    )


def dismiss_dialog(driver: WindowsDriver, expected_window: str, timeout_s: float = 10.0) -> ScreenState:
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
    return wait_window(driver, expected_window, timeout_s=3.0)
