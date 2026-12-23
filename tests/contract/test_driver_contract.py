"""Sürücü sözleşme testleri — her sürücü (Fake; A4'te Android, `-m device`) aynı testleri geçer.

ADR 0002: arayüzden yalnızca serileştirilebilir core modelleri geçer. ADR 0005: yetenekler
`Capability` kümesidir. TDD-2 §5: teardown idempotent, drain_events bloklamaz, desteklenmeyen
aksiyon UNSUPPORTED döner.
"""

from __future__ import annotations

import os
import random
import sys
import tempfile
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from pydantic import BaseModel

from aegis.core.clock import FakeClock, SystemClock
from aegis.core.config import RunConfig
from aegis.core.models import (
    Action,
    ActionResult,
    ActionType,
    AppInfo,
    Capability,
    DeviceInfo,
    Platform,
    PreflightReport,
    ResetLevel,
    ScreenState,
    TargetSpec,
    TelemetrySnapshot,
)
from aegis.drivers.android.adb import AdbClient
from aegis.drivers.android.driver import AndroidDriver
from aegis.drivers.android.sdk import find_sdk_tools
from aegis.drivers.base import UNSUPPORTED, BaseDriver
from aegis.drivers.fake.app_model import load_app_model
from aegis.drivers.fake.driver import FakeDriver
from aegis.drivers.ios.driver import IosDriver
from aegis.drivers.windows.driver import WindowsDriver

ROOT = Path(__file__).resolve().parents[2]
NOTES = ROOT / "tests" / "fixtures" / "fake_apps" / "notes.yaml"
AEGIS_APK = ROOT / "test-targets/android/AegisTarget/app/build/outputs/apk/debug/app-debug.apk"

Subject = tuple[BaseDriver, TargetSpec]


def _fake() -> Subject:
    return FakeDriver(load_app_model(NOTES), FakeClock()), TargetSpec(
        artifact_path=NOTES, platform=Platform.FAKE
    )


def _android() -> Subject:
    """Gerçek cihaz (`-m device`): tek çevrimiçi cihaz veya AEGIS_DEVICE; AegisTarget APK'sı."""
    tools = find_sdk_tools()
    if tools.adb is None or not AEGIS_APK.is_file():
        pytest.skip("adb veya AegisTarget APK'sı yok")
    adb = AdbClient(tools.adb)
    online = [d.serial for d in adb.list_devices() if d.online]
    serial = os.environ.get("AEGIS_DEVICE") or (online[0] if len(online) == 1 else None)
    if serial is None:
        pytest.skip(f"tek çevrimiçi cihaz yok: {online}")
    guard = Path(tempfile.mkdtemp(prefix="aegis-contract-")) / "device_state_guard.json"
    driver = AndroidDriver(
        adb.for_serial(serial), RunConfig(), SystemClock(), random.Random(0), guard, "contract"
    )
    return driver, TargetSpec(artifact_path=AEGIS_APK, platform=Platform.ANDROID)


def _windows() -> Subject:
    directory = os.environ.get("AEGIS_WIN_TARGET")
    if sys.platform != "win32" or not directory or not Path(directory).is_dir():
        pytest.skip("AEGIS_WIN_TARGET Windows derleme klasörü gerekli")
    driver = WindowsDriver(
        RunConfig(),
        SystemClock(),
        Path(tempfile.mkdtemp(prefix="aegis-win-contract-")),
        allow_unisolated=True,
    )
    return driver, TargetSpec(
        artifact_path=Path(directory), platform=Platform.WINDOWS, app_id="AegisTargetWin.exe"
    )


def _ios() -> Subject:
    """Açık bir simülatör (`-m ios`): AEGIS_IOS_SIMULATOR ve düzgün AegisNotlar.app."""
    app, udid = os.environ.get("AEGIS_IOS_CLEAN_APP"), os.environ.get("AEGIS_IOS_SIMULATOR")
    if not app or not udid:
        pytest.skip("AEGIS_IOS_CLEAN_APP ve AEGIS_IOS_SIMULATOR gerekli")
    config = RunConfig.model_validate({"platform": {"ios": {"simulator": udid}}})
    root = Path(tempfile.mkdtemp(prefix="aegis-ios-contract-"))
    return IosDriver(config, SystemClock(), root, "contract"), TargetSpec(
        artifact_path=Path(app), platform=Platform.IOS
    )


FACTORIES: dict[str, Callable[[], Subject]] = {
    "fake": _fake,
    "android": _android,
    "windows": _windows,
    "ios": _ios,
}


@pytest.fixture(
    params=[
        pytest.param("fake"),
        pytest.param("android", marks=pytest.mark.device),
        pytest.param("windows", marks=pytest.mark.windows),
        pytest.param("ios", marks=[pytest.mark.ios, pytest.mark.timeout(900)]),
    ]
)
def subject(request: pytest.FixtureRequest) -> Iterator[Subject]:
    instance, target = FACTORIES[request.param]()
    yield instance, target
    instance.teardown()


def roundtrip(model: BaseModel) -> None:
    assert type(model).model_validate_json(model.model_dump_json()) == model


def test_static_contract(subject: Subject) -> None:
    driver, _ = subject
    assert isinstance(driver.platform, Platform)
    caps = driver.capabilities()
    assert isinstance(caps, frozenset)
    assert all(isinstance(c, Capability) for c in caps)
    report = driver.preflight()
    assert isinstance(report, PreflightReport)
    roundtrip(report)
    info = driver.device_info()
    assert isinstance(info, DeviceInfo)
    roundtrip(info)


def test_teardown_before_setup_and_idempotent(subject: Subject) -> None:
    driver, _ = subject
    driver.teardown()
    driver.teardown()


def test_lifecycle(subject: Subject) -> None:
    driver, target = subject
    app = driver.setup(target, None)
    assert isinstance(app, AppInfo)
    roundtrip(app)
    driver.launch()
    screen = driver.get_screen()
    assert isinstance(screen, ScreenState)
    assert screen.is_target_app
    roundtrip(screen)
    telemetry = driver.collect_telemetry()
    assert isinstance(telemetry, TelemetrySnapshot)
    assert telemetry.process_alive
    roundtrip(telemetry)
    events = driver.drain_events()
    assert isinstance(events, list)
    assert driver.drain_events() == []
    driver.watch_strings(("AGC-x",))
    driver.reset_app_state(ResetLevel.RESTART)
    assert driver.get_screen().is_target_app
    driver.teardown()
    driver.teardown()


def test_perform_returns_matching_results(subject: Subject) -> None:
    driver, target = subject
    driver.setup(target, None)
    driver.launch()
    screen = driver.get_screen()
    clickable = next(e for e in screen.elements if e.clickable)
    actions = [
        Action(action_id="C1", type=ActionType.TAP, target=clickable.locator, origin="explorer"),
        Action(action_id="C2", type=ActionType.BACK, origin="explorer"),
        Action(action_id="C3", type=ActionType.WAIT, params={"ms": 10}, origin="explorer"),
    ]
    for action in actions:
        result = driver.perform(action)
        assert isinstance(result, ActionResult)
        assert result.action_id == action.action_id
        assert result.started_at <= result.ended_at
        roundtrip(result)


def test_unsupported_or_failed_actions_do_not_raise(subject: Subject) -> None:
    driver, target = subject
    driver.setup(target, None)
    driver.launch()
    for kind in ActionType:
        result = driver.perform(Action(action_id="X", type=kind, origin="explorer"))
        assert result.action_id == "X"
        if not result.ok:
            assert result.error_code
        if result.error_code == UNSUPPORTED:
            assert not result.ok
        print(
            f"{kind}: {result.error_code or 'ok'}, {result.ended_at - result.started_at:.1f} sn", flush=True
        )
        if not driver.get_screen().is_target_app:
            driver.launch()
