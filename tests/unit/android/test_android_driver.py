from __future__ import annotations

import random
import zipfile
from pathlib import Path
from typing import Any

import pytest

from aegis.core.clock import FakeClock
from aegis.core.config import RunConfig
from aegis.core.errors import DriverError, InstallFailed
from aegis.core.models import (
    Action,
    ActionType,
    Capability,
    DeviceEventType,
    Platform,
    ResetLevel,
    TargetSpec,
)
from aegis.drivers.android.adb import parse_devices
from aegis.drivers.android.device_info import read_device_info
from aegis.drivers.android.diagnostics import DoctorFacts
from aegis.drivers.android.driver import AndroidDriver
from aegis.drivers.android.install import ApkMeta
from aegis.drivers.android.sdk import SdkTools

from .fakes import FakeAdb, FakeU2, done, fixture

PKG = "com.aegis.target"
PERM = "com.google.android.permissioncontroller"
META = ApkMeta(PKG, "0.0.1", "1", 26, 34, (), True, f"{PKG}.LoginActivity", (f"{PKG}.LoginActivity",))


class DeviceAdb(FakeAdb):
    """getprop/wm/pm/dumpsys/pidof/am yanıtları veren sahte cihaz."""

    def __init__(self) -> None:
        super().__init__()
        self.pid: str | None = "4242"
        self.installed = False
        self.responses[("install",)] = [done("Success\n")] * 10
        self.shell_handler = self._answer

    def run(self, *args: str, timeout_s: float | None = None, check: bool = True) -> Any:
        if args[0] == "install":
            self.installed = True
        if args[0] == "uninstall":
            self.calls.append(args)
            self.installed = False
            return done("Success\n")
        return super().run(*args, timeout_s=timeout_s, check=check)

    def _answer(self, argv: list[str]) -> Any:
        if argv == ["getprop"]:
            return done(fixture("getprop_api34_emulator.txt"))
        if argv[:1] == ["getprop"]:
            return done("en-US\n")
        if argv[:2] == ["wm", "size"]:
            return done("Physical size: 1080x2400\n")
        if argv[:2] == ["pm", "path"]:
            return done(
                f"package:/data/app/{PKG}/base.apk\n" if self.installed else "", rc=0 if self.installed else 1
            )
        if argv[:2] == ["dumpsys", "package"]:
            return done("    versionCode=1 minSdk=26 targetSdk=34\n")
        if argv[:1] == ["pidof"]:
            return done(f"{self.pid}\n" if self.pid else "", rc=0 if self.pid else 1)
        if argv[:2] == ["am", "start"]:
            return done("Status: ok\nTotalTime: 300\n")
        return None


def make_apk(path: Path) -> Path:
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("AndroidManifest.xml", b"\x03\x00")
    return path


def build(
    tmp_path: Path, screens: list[str], app: tuple[str, str] = (PKG, ".MainActivity"), **cfg: Any
) -> Any:
    adb = DeviceAdb()
    device = FakeU2(screens, app)
    config = RunConfig.model_validate({"platform": {"android": cfg}}) if cfg else RunConfig()
    driver = AndroidDriver(
        adb,
        config,
        FakeClock(),
        random.Random(3),
        tmp_path / "device_state_guard.json",
        "run1",
        apk_meta=META,
        u2_connect=lambda serial: device,
    )
    target = TargetSpec(artifact_path=make_apk(tmp_path / "app.apk"), platform=Platform.ANDROID, app_id=PKG)
    return driver, adb, device, target


def test_capabilities_are_honest(tmp_path: Path) -> None:
    driver, *_ = build(tmp_path, [fixture("ui_compose_main.xml")])
    caps = driver.capabilities()
    assert Capability.UI_TREE in caps
    assert Capability.RAPID_TAP in caps
    for not_yet in (
        Capability.CRASH_EVENTS,
        Capability.MEMORY_METRICS,
        Capability.NETWORK_PROXY,
        Capability.RESET_SNAPSHOT,
        Capability.APP_STORAGE_READ,
        Capability.EXIT_REASON,
    ):
        assert not_yet not in caps


def test_full_lifecycle_with_permission_dialog(tmp_path: Path) -> None:
    driver, adb, device, target = build(
        tmp_path, [fixture("ui_permission_dialog.xml"), fixture("ui_compose_main.xml")], app=(PERM, ".Grant")
    )
    with pytest.raises(DriverError, match="setup"):
        driver.get_screen()
    info = driver.setup(target, None)
    assert (info.app_id, info.launcher_entry, info.debuggable) == (PKG, f"{PKG}.LoginActivity", True)
    assert adb.calls[0][:3] == ("install", "-r", "-g")
    assert adb.settings[("global", "window_animation_scale")] == "0"
    assert driver.guard is not None
    assert driver.guard.path.is_file()

    driver.launch()
    device.on_click = lambda x, y: setattr(device, "app", (PKG, ".MainActivity"))
    screen = driver.get_screen()
    assert screen.is_target_app
    assert screen.window_name == ".MainActivity"
    assert screen.screen_hash.startswith("s:")
    [event] = driver.drain_events()
    assert event.type is DeviceEventType.SYSTEM_DIALOG
    assert event.metadata["dialog"] == "permission"
    assert event.metadata["choice"] in {"allow", "deny"}
    assert driver.drain_events() == []

    fab = next(e for e in screen.elements if e.locator.resource_id == "new_note")
    result = driver.perform(
        Action(action_id="A1", type=ActionType.TAP, target=fab.locator, origin="explorer")
    )
    assert result.ok
    rotated = driver.perform(Action(action_id="A2", type=ActionType.ROTATE, origin="stress"))
    assert rotated.ok
    assert driver._screen_size == (2400, 1080)

    telemetry = driver.collect_telemetry()
    assert (telemetry.process_alive, telemetry.pid, telemetry.in_foreground) == (True, 4242, True)
    adb.pid = None
    assert not driver.collect_telemetry().process_alive

    shot = driver.capture_screenshot(tmp_path / "ev" / "s.png")
    assert shot.is_file()
    assert not driver._secure_windows
    device.fail.add("black")
    driver.capture_screenshot(tmp_path / "ev" / "b.png")
    assert ".MainActivity" in driver._secure_windows
    assert driver.get_screen().secure_window

    driver.watch_strings(("canary",))
    driver.teardown()
    driver.teardown()  # idempotent
    assert ("stop_uiautomator",) in device.log
    assert ("global", "window_animation_scale") not in adb.settings  # özgün değer (tanımsız) geri geldi
    assert driver.guard.is_clean()


def test_screen_when_tree_unreadable(tmp_path: Path) -> None:
    driver, _adb, device, target = build(
        tmp_path, [fixture("ui_compose_main.xml")], ui={"fallback_uiautomator_cli": False}
    )
    driver.setup(target, None)
    device.fail.add("dump")
    screen = driver.get_screen()
    assert not screen.tree_available
    assert screen.elements == ()
    assert screen.screen_hash == "s:notree:com.aegis.target/.MainActivity"


def test_reset_levels(tmp_path: Path) -> None:
    driver, adb, _device, target = build(tmp_path, [fixture("ui_compose_main.xml")])
    driver.setup(target, None)
    driver.reset_app_state(ResetLevel.RESTART)
    assert ("shell", f"am force-stop {PKG}") in adb.calls
    driver.reset_app_state(ResetLevel.CLEAR_DATA)
    assert ("shell", f"pm clear {PKG}") in adb.calls
    driver.reset_app_state(ResetLevel.REINSTALL)
    assert ("uninstall", PKG) in adb.calls
    with pytest.raises(DriverError, match="desteklenmiyor"):
        driver.reset_app_state(ResetLevel.SNAPSHOT)
    via_action = driver.perform(
        Action(action_id="A3", type=ActionType.RESET, params={"level": "restart"}, origin="recovery")
    )
    assert via_action.ok


def test_install_not_verified(tmp_path: Path) -> None:
    driver, adb, _device, target = build(tmp_path, [fixture("ui_compose_main.xml")])
    adb.shell_handler = lambda argv: done("", rc=1) if argv[:2] == ["pm", "path"] else adb._answer(argv)
    with pytest.raises(InstallFailed, match="doğrulanamadı"):
        driver.setup(target, None)


def test_teardown_reports_errors(tmp_path: Path) -> None:
    driver, _adb, device, target = build(tmp_path, [fixture("ui_compose_main.xml")])
    driver.setup(target, None)

    def broken() -> None:
        raise RuntimeError("bağlantı koptu")

    device.stop_uiautomator = broken  # type: ignore[method-assign]
    with pytest.raises(DriverError, match="uiautomator durdurulamadı"):
        driver.teardown()
    (tmp_path / "x").mkdir()
    fresh, *_ = build(tmp_path / "x", [fixture("ui_compose_main.xml")])
    fresh.teardown()  # setup hiç çağrılmadı: sorunsuz


def _facts(**overrides: Any) -> DoctorFacts:
    base: dict[str, Any] = {
        "tools": SdkTools(Path("sdk"), Path("adb"), Path("emu"), ()),
        "adb_version": (36, 0, 2),
        "devices": tuple(parse_devices(fixture("adb_devices_l_emulator.txt"))),
        "device": read_device_info(DeviceAdb()),
    }
    base.update(overrides)
    return DoctorFacts(**base)


def test_preflight(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("aegis.drivers.android.driver.collect", lambda **_: _facts())
    driver, adb, device, _target = build(tmp_path, [fixture("ui_compose_main.xml")])
    report = driver.preflight()
    names = {c.name: c for c in report.checks}
    assert not report.blocked
    assert {"adb", "device", "api_level", "apk_min_sdk", "locale", "uiautomator2"} <= set(names)
    assert names["locale"].ok

    def refuse(serial: str) -> Any:
        raise ConnectionError("sunucu yok")

    broken = AndroidDriver(
        adb,
        RunConfig(),
        FakeClock(),
        random.Random(0),
        tmp_path / "g.json",
        "r",
        apk_meta=META,
        u2_connect=refuse,
    )
    report = broken.preflight()
    assert report.blocked
    assert any(c.name == "uiautomator2" and not c.ok for c in report.checks)

    monkeypatch.setattr("aegis.drivers.android.driver.collect", lambda **_: _facts(devices=()))
    offline = AndroidDriver(
        FakeAdb(serial=None),
        RunConfig(),
        FakeClock(),
        random.Random(0),
        tmp_path / "g2.json",
        "r",
        apk_meta=META,
        u2_connect=lambda s: device,
    )
    report = offline.preflight()
    assert report.blocked
    assert "uiautomator2" not in {c.name for c in report.checks}
    with pytest.raises(DriverError, match="cihaz seçilmedi"):
        offline._connect()
