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


# ---------------------------------------------------------------- aegis run: cihaz seçimi
class _Adb:
    def __init__(self, devices: str) -> None:
        from aegis.drivers.android.adb import parse_devices

        self._devices = parse_devices(devices)
        self.serial: str | None = None

    def list_devices(self) -> list:  # type: ignore[type-arg]
        return self._devices

    def for_serial(self, serial: str) -> _Adb:
        child = _Adb("")
        child._devices = self._devices
        child.serial = serial
        return child


def _select(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, devices: str, **android: object):  # type: ignore[no-untyped-def]
    from aegis.cli.commands import run as run_cmd
    from aegis.core.config import RunConfig
    from aegis.core.rundir import RunDir

    events: list[str] = []
    monkeypatch.setattr(run_cmd, "find_sdk_tools", lambda: SdkTools(None, Path("adb"), Path("emu"), ()))
    monkeypatch.setattr(run_cmd, "AdbClient", lambda *_a, **_k: _Adb(devices))
    monkeypatch.setattr(
        run_cmd, "find_running", lambda adb, avd: "emulator-5556" if avd == "running" else None
    )

    def start(emulator: Path, adb: object, avd: str, **kwargs: object):  # type: ignore[no-untyped-def]
        from aegis.drivers.android.emulator import EmulatorHandle

        events.append(f"start:{avd}:{kwargs['headless']}")
        return EmulatorHandle(avd=avd, serial="emulator-5558", owned=True)

    def boot(device: object, timeout: float, handle: object = None) -> None:
        events.append(f"boot:{timeout}")
        if android.get("avd_name") == "broken":
            from aegis.core.errors import DriverTimeout

            raise DriverTimeout("açılmadı")
        if android.get("avd_name") == "ctrl_c":
            raise KeyboardInterrupt

    monkeypatch.setattr(run_cmd, "start_avd", start)
    monkeypatch.setattr(run_cmd, "wait_boot", boot)
    monkeypatch.setattr(run_cmd, "kill", lambda adb, handle: events.append("kill"))
    config = RunConfig.model_validate({"platform": {"android": android}})
    adb, handle = run_cmd._android_device(config, RunDir(tmp_path))
    return adb.serial, handle, events


def test_run_device_selection(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from .fakes import fixture

    one = fixture("adb_devices_l_emulator.txt")
    mixed = fixture("adb_devices_l_mixed.txt")
    assert _select(monkeypatch, tmp_path, one)[:2] == ("emulator-5554", None)  # tek cihaz
    assert _select(monkeypatch, tmp_path, mixed)[0] is None  # çok cihaz: preflight engeller
    assert _select(monkeypatch, tmp_path, mixed, device_serial="R58M40ABCDE")[0] == "R58M40ABCDE"
    serial, handle, _ = _select(monkeypatch, tmp_path, mixed, avd_name="running")
    assert (serial, handle.owned) == ("emulator-5556", False)  # açık AVD'ye dokunulmaz
    serial, handle, events = _select(monkeypatch, tmp_path, "", avd_name="aegis34", headless=True)
    assert (serial, handle.owned) == ("emulator-5558", True)
    assert events == ["start:aegis34:True", "boot:180.0"]
    serial, handle, _ = _select(monkeypatch, tmp_path, "", device_serial="gone", avd_name="aegis34")
    assert handle.owned  # istenen seri yok ama AVD verildi → başlat
    from aegis.core.errors import DriverTimeout

    with pytest.raises(DriverTimeout):
        _select(monkeypatch, tmp_path, "", avd_name="broken")


def test_interrupt_during_boot_stops_the_emulator(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    with pytest.raises(KeyboardInterrupt):
        _select(monkeypatch, tmp_path, "", avd_name="ctrl_c")
    killed: list[str] = []
    monkeypatch.setattr(run_cmd, "kill", lambda adb, handle: killed.append(handle.serial))
    with pytest.raises(KeyboardInterrupt):
        run_cmd._android_device(
            RunConfig.model_validate({"platform": {"android": {"avd_name": "ctrl_c"}}}), RunDir(tmp_path)
        )
    assert killed == ["emulator-5558"]


def test_run_android_requires_tools(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from aegis.cli.commands import run as run_cmd
    from aegis.core.config import RunConfig
    from aegis.core.errors import ConfigError
    from aegis.core.rundir import RunDir

    monkeypatch.setattr(run_cmd, "find_sdk_tools", lambda: NO_SDK)
    with pytest.raises(ConfigError, match="adb bulunamadı"):
        run_cmd._android_device(RunConfig(), RunDir(tmp_path))
    monkeypatch.setattr(run_cmd, "find_sdk_tools", lambda: SdkTools(None, Path("adb"), None, ()))
    monkeypatch.setattr(run_cmd, "AdbClient", lambda *_a, **_k: _Adb(""))
    monkeypatch.setattr(run_cmd, "find_running", lambda adb, avd: None)
    config = RunConfig.model_validate({"platform": {"android": {"avd_name": "aegis34"}}})
    with pytest.raises(ConfigError, match="emulator"):
        run_cmd._android_device(config, RunDir(tmp_path))
