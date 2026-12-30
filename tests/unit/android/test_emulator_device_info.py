from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest

from aegis.core.clock import FakeClock
from aegis.core.errors import DeviceUnavailable, DriverError, DriverTimeout
from aegis.drivers.android import emulator
from aegis.drivers.android.device_info import device_info_from, parse_getprop, parse_wm_size, read_device_info
from aegis.drivers.android.emulator import BootStatus, EmulatorHandle

from .fakes import FakeAdb, done, fixture


def test_parse_accel_check() -> None:
    assert emulator.parse_accel_check(0, "accel:\n0\nWHPX(10.0.26300) is installed and usable.\naccel\n") == (
        True,
        "WHPX(10.0.26300) is installed and usable.",
    )
    ok, detail = emulator.parse_accel_check(1, "accel:\n1\nWHPX is not installed or is not usable.\naccel\n")
    assert not ok
    assert "not installed" in detail
    assert emulator.parse_accel_check(0, "") == (False, "çıktı yok")


def test_parse_snapshot_list() -> None:
    assert emulator.parse_snapshot_list(fixture("snapshot_list.txt")) == [
        "aegis_com.aegis.target_5554_ab12cd34",
        "default_boot",
    ]
    assert emulator.parse_snapshot_list("There is no snapshot available.\nOK\n") == []


class BootAdb(FakeAdb):
    def __init__(self, ready_after: int) -> None:
        super().__init__()
        self.ready_after = ready_after
        self.polls = 0

    def run(self, *args: str, timeout_s: float | None = None, check: bool = True) -> Any:
        if args[0] == "get-state":
            self.polls += 1
            return done("device\n" if self.polls >= 2 else "", rc=0 if self.polls >= 2 else 1)
        if args[0] == "shell":
            line = args[1]
            ready = self.polls >= self.ready_after
            if "sys.boot_completed" in line:
                return done("1\n" if ready else "\n")
            if "init.svc.bootanim" in line:
                return done("stopped\n" if ready else "running\n")
            if "pm path android" in line:
                return done(
                    "package:/system/framework/framework-res.apk\n" if ready else "", rc=0 if ready else 1
                )
        return super().run(*args, timeout_s=timeout_s, check=check)


def test_wait_boot_success_and_timeout() -> None:
    clock = FakeClock()
    status = emulator.wait_boot(BootAdb(ready_after=4), 60, clock=clock, poll_s=2)
    assert status.ready
    assert clock.now() == 6
    with pytest.raises(DriverTimeout, match="açılmadı"):
        emulator.wait_boot(BootAdb(ready_after=100), 10, clock=FakeClock(), poll_s=2)
    assert not BootStatus(online=True).ready


def test_wait_boot_detects_dead_process() -> None:
    class Dead:
        returncode = 3

        def poll(self) -> int:
            return 3

    handle = EmulatorHandle("aegis34", "emulator-5554", owned=True, process=Dead(), log_path=Path("e.log"))  # type: ignore[arg-type]
    with pytest.raises(DeviceUnavailable, match="çıkış kodu 3"):
        emulator.wait_boot(BootAdb(ready_after=1), 10, clock=FakeClock(), handle=handle)


class EmuAdb(FakeAdb):
    def __init__(self, devices: str, names: dict[str, str]) -> None:
        super().__init__(serial=None)
        self.devices_text = devices
        self.names = names
        self.killed: list[str | None] = []

    def list_devices(self) -> list[Any]:
        from aegis.drivers.android.adb import parse_devices

        return parse_devices(self.devices_text)

    def for_serial(self, serial: str) -> EmuAdb:
        child = EmuAdb(self.devices_text, self.names)
        child.serial = serial
        child.killed = self.killed
        return child

    def run(self, *args: str, timeout_s: float | None = None, check: bool = True) -> Any:
        if args[:3] == ("emu", "avd", "name"):
            name = self.names.get(self.serial or "")
            return done(f"{name}\nOK\n") if name else done("", rc=1)
        if args[:2] == ("emu", "kill"):
            self.killed.append(self.serial)
            return done("OK\n")
        if args[:3] == ("emu", "avd", "snapshot"):
            return (
                done("KO: no such snapshot\n")
                if args[-1] == "missing"
                else done(fixture("snapshot_list.txt"))
            )
        return super().run(*args, timeout_s=timeout_s, check=check)


def test_start_avd_reuses_running_instance(monkeypatch: pytest.MonkeyPatch) -> None:
    adb = EmuAdb(fixture("adb_devices_l_mixed.txt"), {"emulator-5554": "aegis34"})
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: pytest.fail("başlatılmamalıydı"))
    handle = emulator.start_avd(Path("emulator"), adb, "aegis34")
    assert (handle.serial, handle.owned) == ("emulator-5554", False)
    assert emulator.kill(adb, handle) is False
    assert adb.killed == []


def test_start_avd_new_instance(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    adb = EmuAdb(fixture("adb_devices_l_mixed.txt"), {"emulator-5554": "other"})
    started: list[list[str]] = []

    class Proc:
        def wait(self, timeout: float) -> int:
            return 0

    def popen(args: list[str], **kwargs: Any) -> Proc:
        assert "shell" not in kwargs
        started.append(args)
        return Proc()

    monkeypatch.setattr(subprocess, "Popen", popen)
    handle = emulator.start_avd(
        Path("emulator"), adb, "aegis34", writable_system=True, read_only=True, log_path=tmp_path / "emu.log"
    )
    assert handle.serial == "emulator-5558"  # 5554 ve 5556 dolu
    assert handle.port == 5558
    assert handle.owned
    args = started[0]
    assert args[:3] == ["emulator", "-avd", "aegis34"]
    for flag in ("-no-window", "-writable-system", "-read-only", "-no-boot-anim", "-no-snapshot-save"):
        assert flag in args
    assert emulator.kill(adb.for_serial(handle.serial), handle)
    assert adb.killed == ["emulator-5558"]


@pytest.mark.parametrize(
    ("headless", "gpu", "expected"),
    [
        (True, None, "swiftshader_indirect"),
        (True, "swangle_indirect", "swangle_indirect"),
        (False, "host", "host"),
        (False, None, None),
    ],
)
def test_start_avd_gpu(
    monkeypatch: pytest.MonkeyPatch, headless: bool, gpu: str | None, expected: str | None
) -> None:
    started: list[list[str]] = []
    monkeypatch.setattr(subprocess, "Popen", lambda args, **_k: started.append(args))
    emulator.start_avd(Path("emulator"), EmuAdb("", {}), "aegis34", headless=headless, gpu=gpu)
    [args] = started
    assert (args[args.index("-gpu") + 1] if "-gpu" in args else None) == expected


def test_death_note_only_for_an_emulator_that_closed_by_itself() -> None:
    class Proc:
        def __init__(self, code: int | None) -> None:
            self.code = code

        def poll(self) -> int | None:
            return self.code

    def note(code: int | None, *, owned: bool = True, gpu: str | None = None) -> str | None:
        handle = EmulatorHandle("a", "emulator-5554", owned=owned, process=Proc(code), log_path=Path("e.log"))  # type: ignore[arg-type]
        return emulator.death_note(handle, gpu)

    assert note(None) is None
    assert note(139, owned=False) is None
    assert emulator.death_note(EmulatorHandle("a", "emulator-5554", owned=True)) is None
    text = note(139) or ""
    assert "139" in text
    assert "e.log" in text
    assert "emulator_gpu: swangle_indirect" in text
    assert "emulator_gpu: swiftshader_indirect" in (note(132, gpu="swangle_indirect") or "")


def test_free_port_exhausted() -> None:
    lines = "".join(f"emulator-{p} device\n" for p in range(5554, 5586, 2))
    with pytest.raises(DeviceUnavailable, match="boş"):
        emulator.free_port(EmuAdb(lines, {}))


def test_snapshots() -> None:
    adb = EmuAdb("", {}).for_serial("emulator-5554")
    assert emulator.snapshot_list(adb)[0].startswith("aegis_")
    emulator.snapshot_save(adb, "clean")
    with pytest.raises(DriverError, match="başarısız"):
        emulator.snapshot_load(adb, "missing")


def test_list_avds_and_accel(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_run(args: list[str], **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        if args[-1] == "-list-avds":
            return subprocess.CompletedProcess(args, 0, b"INFO    | something\naegis30\r\naegis34\n\n", b"")
        return subprocess.CompletedProcess(
            args, 0, b"accel:\n0\nWHPX(10.0) is installed and usable.\naccel\n", b""
        )

    monkeypatch.setattr(subprocess, "run", fake_run)
    assert emulator.list_avds(Path("emulator")) == ["aegis30", "aegis34"]
    assert emulator.accel_check(Path("emulator"))[0]

    def broken(args: list[str], **kwargs: Any) -> None:
        raise OSError("yok")

    monkeypatch.setattr(subprocess, "run", broken)
    assert emulator.accel_check(Path("emulator")) == (False, "accel-check çalıştırılamadı: yok")


def test_getprop_and_device_info() -> None:
    props = parse_getprop(fixture("getprop_api34_emulator.txt"))
    info = device_info_from("emulator-5554", props, parse_wm_size("Physical size: 1080x2400\n"))
    assert (info.api_level, info.os_version, info.abi) == (34, "14", "x86_64")
    assert (info.screen_width, info.screen_height) == (1080, 2400)
    assert info.is_emulator
    assert info.is_rooted
    phone = device_info_from(
        "R58",
        parse_getprop(fixture("getprop_api29_device.txt")),
        parse_wm_size(fixture("wm_size_override.txt")),
    )
    assert (phone.api_level, phone.model, phone.is_emulator, phone.is_rooted) == (29, "Pixel 3", False, False)
    assert (phone.screen_width, phone.screen_height) == (720, 1600)  # Override geçerli
    assert device_info_from("x", {}, None).api_level is None
    assert parse_wm_size("garbage") is None


def test_read_device_info() -> None:
    adb = FakeAdb()
    adb.responses[("shell",)] = [
        done(fixture("getprop_api34_emulator.txt")),
        done("Physical size: 1080x2400\n"),
    ]
    assert read_device_info(adb).api_level == 34
