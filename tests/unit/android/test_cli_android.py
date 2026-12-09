from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from aegis.cli.app import app
from aegis.drivers.android.device_state import DeviceStateGuard
from aegis.drivers.android.diagnostics import DoctorFacts
from aegis.drivers.android.sdk import SdkTools

from .fakes import FakeAdb

runner = CliRunner()
NO_SDK = SdkTools(None, None, None, ())
SDK = SdkTools(Path("sdk"), Path("adb"), None, ())


def test_doctor_missing_sdk_exits_4(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr("aegis.cli.commands.doctor.collect", lambda **_: DoctorFacts(tools=NO_SDK))
    result = runner.invoke(app, ["doctor", "--platform", "android", "--reports", str(tmp_path)])
    assert result.exit_code == 4, result.output
    assert "ANDROID_HOME" in result.output
    assert "ENGEL" in result.output


def test_doctor_other_platform() -> None:
    result = runner.invoke(app, ["doctor", "--platform", "fake"])
    assert result.exit_code == 0


def _guarded_run(tmp_path: Path, adb: FakeAdb) -> Path:
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    guard = DeviceStateGuard.create(adb, run_dir / "device_state_guard.json", "r", "emulator-5554", "t")
    guard.set_setting("global", "window_animation_scale", "0")
    return run_dir


def test_doctor_restore_and_check_clean(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    adb = FakeAdb()
    adb.settings[("global", "window_animation_scale")] = "1.0"
    run_dir = _guarded_run(tmp_path, adb)
    monkeypatch.setattr("aegis.cli.commands.doctor.find_sdk_tools", lambda: SDK)
    monkeypatch.setattr("aegis.cli.commands.doctor.AdbClient", lambda *_a, **_k: adb)
    dirty = runner.invoke(app, ["doctor", "--check-clean", str(run_dir)])
    assert dirty.exit_code == 1
    assert "TEMİZ DEĞİL" in dirty.output
    restored = runner.invoke(app, ["doctor", "--restore", str(run_dir)])
    assert restored.exit_code == 0, restored.output
    assert "cihaz temiz" in restored.output
    assert adb.settings[("global", "window_animation_scale")] == "1.0"
    assert runner.invoke(app, ["doctor", "--check-clean", str(run_dir)]).exit_code == 0


def test_doctor_restore_without_guard_or_adb(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    result = runner.invoke(app, ["doctor", "--restore", str(tmp_path)])
    assert result.exit_code == 0
    assert "guard dosyası yok" in result.output
    run_dir = _guarded_run(tmp_path, FakeAdb())
    monkeypatch.setattr("aegis.cli.commands.doctor.find_sdk_tools", lambda: NO_SDK)
    assert runner.invoke(app, ["doctor", "--restore", str(run_dir)]).exit_code == 3


def test_devices(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("aegis.cli.commands.devices.find_sdk_tools", lambda: NO_SDK)
    assert runner.invoke(app, ["devices"]).exit_code == 3

    class Listing(FakeAdb):
        def list_devices(self) -> list:  # type: ignore[type-arg]
            from aegis.drivers.android.adb import parse_devices

            from .fakes import fixture

            return parse_devices(fixture("adb_devices_l_mixed.txt"))

    monkeypatch.setattr(
        "aegis.cli.commands.devices.find_sdk_tools", lambda: SdkTools(None, Path("adb"), Path("emu"), ())
    )
    monkeypatch.setattr("aegis.cli.commands.devices.AdbClient", lambda *_a, **_k: Listing())
    monkeypatch.setattr("aegis.cli.commands.devices.list_avds", lambda _p: ["aegis34"])
    result = runner.invoke(app, ["devices"])
    assert result.exit_code == 0, result.output
    assert "emulator-5554" in result.output
    assert "unauthorized" in result.output
    assert "aegis34" in result.output
