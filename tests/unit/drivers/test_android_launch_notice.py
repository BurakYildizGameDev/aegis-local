"""Android açılış çıktısı ve app_start bildirimi testleri."""

from __future__ import annotations

import random
import shlex
from pathlib import Path
from typing import Any

import pytest

from aegis.core.clock import FakeClock
from aegis.core.config import AndroidInputConfig, RunConfig
from aegis.core.models import AppInfo, ResetLevel
from aegis.drivers.android.adb import AdbClient, CompletedCommand
from aegis.drivers.android.driver import AndroidDriver
from aegis.drivers.android.input import AppTarget, InputPerformer
from aegis.drivers.android.install import ApkMeta
from aegis.drivers.android.ui import UiReader

PKG = "com.aegis.target"
META = ApkMeta(PKG, "1.0", "1", 26, 34, (), True, ".MainActivity", (".MainActivity",))


class _FakeAdb(AdbClient):
    """am start -W için istenen çıktıyı döndüren sahte adb istemcisi."""

    def __init__(self, am_output: str) -> None:
        super().__init__(Path("adb"), "emulator-5554")
        self.am_output = am_output
        self.calls: list[tuple[str, ...]] = []

    def run(self, *args: str, timeout_s: float | None = None, check: bool = True) -> CompletedCommand:
        del timeout_s, check
        self.calls.append(args)
        if args and args[0] == "shell":
            argv = shlex.split(args[1])
            if argv[:2] == ["am", "start"]:
                return CompletedCommand(("adb",), 0, self.am_output, "", 0.0)
        return CompletedCommand(("adb",), 0, "", "", 0.0)


class _FakeU2:
    """InputPerformer ve UiReader için en küçük sahte uiautomator2 cihazı."""

    def click(self, x: int | float, y: int | float) -> None:
        del x, y

    def long_click(self, x: int | float, y: int | float, duration: float = 0.5) -> None:
        del x, y, duration

    def swipe(
        self,
        fx: int | float,
        fy: int | float,
        tx: int | float,
        ty: int | float,
        duration: float | None = None,
        steps: int | None = None,
    ) -> None:
        del fx, fy, tx, ty, duration, steps

    def press(self, key: int | str) -> None:
        del key

    def set_orientation(self, value: str) -> None:
        del value

    def send_keys(self, text: str, clear: bool = False) -> None:
        del text, clear

    def clear_text(self) -> None:
        return None

    def dump_hierarchy(
        self, compressed: bool = False, pretty: bool = False, max_depth: int | None = None
    ) -> str:
        del compressed, pretty, max_depth
        return "<hierarchy/>"

    def app_current(self) -> dict[str, Any]:
        return {"package": PKG, "activity": ".MainActivity"}

    def __call__(self, **kwargs: Any) -> Any:
        del kwargs
        return None


def _make_performer(adb: _FakeAdb, device: _FakeU2 | None = None) -> InputPerformer:
    return InputPerformer(
        device or _FakeU2(),
        adb,
        FakeClock(),
        AndroidInputConfig(),
        AppTarget(PKG, ".MainActivity"),
        (1080, 2400),
    )


def _make_driver(tmp_path: Path, am_output: str) -> AndroidDriver:
    adb = _FakeAdb(am_output)
    device = _FakeU2()
    driver = AndroidDriver(
        adb,
        RunConfig(),
        FakeClock(),
        random.Random(1),
        tmp_path / "guard.json",
        "run-1",
        apk_meta=META,
        u2_connect=lambda _serial: device,
    )
    driver._app = AppInfo(app_id=PKG, version_name="1.0", version_code="1", launcher_entry=".MainActivity")
    driver.reader = UiReader(device, adb, 5.0, False)
    driver.performer = _make_performer(adb, device)
    return driver


@pytest.mark.parametrize(
    ("am_output", "expected_state", "expected_ms"),
    [
        ("Status: ok\nLaunchState: COLD\nTotalTime: 6123\nWaitTime: 6150\n", "COLD", 6123),
        ("Status: ok\nLaunchState: WARM\nTotalTime: 1450\n", "WARM", 1450),
        ("Status: ok\nLaunchState: HOT\nTotalTime: 320\n", "HOT", 320),
        ("Status: ok\nTotalTime: 4800\n", None, 4800),
        ("Status: ok\nLaunchState: COLD\n", "COLD", None),
        ("Status: ok\r\nLaunchState: COLD\r\nTotalTime: 5432\r\nComplete\r\n", "COLD", 5432),
    ],
)
def test_input_performer_launch_parses_am_start_output(
    am_output: str, expected_state: str | None, expected_ms: int | None
) -> None:
    """InputPerformer.launch() am start -W çıktısından LaunchState ve TotalTime değerlerini okur."""
    adb = _FakeAdb(am_output)
    performer = _make_performer(adb)
    result = performer.launch()
    assert any(call[0] == "shell" and call[1].startswith("am start -W ") for call in adb.calls)
    assert result == {"achieved": {"total_time_ms": expected_ms, "launch_state": expected_state}}


def test_android_driver_launch_records_app_start_in_notices(tmp_path: Path) -> None:
    """AndroidDriver.launch() sonrası app_start bildirimi drain_events yerine _notices içine yazılır."""
    driver = _make_driver(tmp_path, "Status: ok\nLaunchState: COLD\nTotalTime: 6500\n")
    try:
        driver.launch()
        assert driver.drain_events() == []
        assert driver._notices == [{"name": "app_start", "total_ms": 6500, "state": "COLD"}]
        assert driver.drain_notices() == [{"name": "app_start", "total_ms": 6500, "state": "COLD"}]
        assert driver._notices == []
    finally:
        driver.teardown()


def test_android_driver_reset_app_state_records_app_start_notice(tmp_path: Path) -> None:
    """AndroidDriver.reset_app_state() yeniden başlatma yolunda da app_start bildirimi üretir."""
    driver = _make_driver(tmp_path, "Status: ok\r\nLaunchState: COLD\r\nTotalTime: 5800\r\n")
    try:
        driver.reset_app_state(ResetLevel.RESTART)
        assert driver.drain_events() == []
        assert driver._notices == [{"name": "app_start", "total_ms": 5800, "state": "COLD"}]
    finally:
        driver.teardown()


def test_android_driver_launch_without_total_time_emits_no_notice(tmp_path: Path) -> None:
    """TotalTime satırı yoksa ne launch() ne reset_app_state() app_start bildirimi ekler."""
    driver = _make_driver(tmp_path, "Status: ok\nLaunchState: COLD\n")
    try:
        driver.launch()
        assert driver._notices == []
        driver.reset_app_state(ResetLevel.RESTART)
        assert driver._notices == []
        assert driver.drain_events() == []
    finally:
        driver.teardown()
