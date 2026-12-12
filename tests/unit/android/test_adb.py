from __future__ import annotations

import json
import shlex
import subprocess
from pathlib import Path
from typing import Any

import pytest

from aegis.core.errors import DeviceUnavailable, DriverError, DriverTimeout, InstallFailed
from aegis.drivers.android.adb import (
    AdbClient,
    CompletedCommand,
    classify_error,
    install_failure_code,
    parse_adb_version,
    parse_devices,
    quote_shell,
)

from .fakes import fixture

# Fuzz payload'larından seçilmiş, cihaz kabuğunda YORUMLANMAMASI gereken girdiler
# (cihaz testi de aynı dosyayı kullanır).
HOSTILE_PAYLOADS: list[str] = json.loads(fixture("hostile_payloads.json"))


@pytest.mark.parametrize("payload", HOSTILE_PAYLOADS)
def test_quoting_roundtrip(payload: str) -> None:
    line = quote_shell(["am", "start", "-d", payload])
    assert shlex.split(line) == ["am", "start", "-d", payload]


def test_shell_passes_single_quoted_command(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[list[str]] = []

    def fake_run(args: list[str], **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        assert "shell" not in kwargs  # host kabuğu kullanılmaz
        seen.append(args)
        return subprocess.CompletedProcess(args, 0, b"ok\r\n", b"")

    monkeypatch.setattr(subprocess, "run", fake_run)
    adb = AdbClient(Path("adb"), "emulator-5554")
    result = adb.shell("printf", "%s", "$(id)")
    assert seen[0] == ["adb", "-s", "emulator-5554", "shell", "printf %s '$(id)'"]
    assert result.stdout == "ok\n"
    with pytest.raises(ValueError, match="en az"):
        adb.shell()


def test_errors_are_classified(monkeypatch: pytest.MonkeyPatch) -> None:
    outputs = {
        "offline": (1, b"", b"error: device offline\n"),
        "missing": (1, b"", b"adb.exe: device 'emulator-5554' not found\n"),
        "install": (0, fixture("install_failed_test_only.txt").encode(), b""),
        "other": (1, b"", b"boom\n"),
    }

    def fake_run(args: list[str], **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        rc, out, err = outputs[args[-1]]
        return subprocess.CompletedProcess(args, rc, out, err)

    monkeypatch.setattr(subprocess, "run", fake_run)
    adb = AdbClient(Path("adb"))
    with pytest.raises(DeviceUnavailable, match="offline"):
        adb.run("offline")
    with pytest.raises(DeviceUnavailable, match="not found"):
        adb.run("missing")
    with pytest.raises(InstallFailed) as exc:
        adb.run("install")
    assert exc.value.code == "INSTALL_FAILED_TEST_ONLY"
    with pytest.raises(DriverError, match="rc=1"):
        adb.run("other")
    assert adb.run("other", check=False).rc == 1


def test_timeout_and_missing_binary(monkeypatch: pytest.MonkeyPatch) -> None:
    def timeout(args: list[str], **kwargs: Any) -> None:
        raise subprocess.TimeoutExpired(args, kwargs["timeout"])

    monkeypatch.setattr(subprocess, "run", timeout)
    with pytest.raises(DriverTimeout, match="zaman aşımı"):
        AdbClient(Path("adb")).run("shell", "sleep 100", timeout_s=1)
    with pytest.raises(DriverTimeout):
        AdbClient(Path("adb")).exec_out("screencap", "-p")

    def missing(args: list[str], **kwargs: Any) -> None:
        raise FileNotFoundError(args[0])

    monkeypatch.setattr(subprocess, "run", missing)
    with pytest.raises(DeviceUnavailable, match="bulunamadı"):
        AdbClient(Path("adb")).run("devices")


def test_exec_out_binary(monkeypatch: pytest.MonkeyPatch) -> None:
    payload = b"\x89PNG\r\n\x1a\n\x00"

    def fake_run(args: list[str], **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        if args[-1] == "fail":
            return subprocess.CompletedProcess(args, 1, b"", b"error: device offline")
        return subprocess.CompletedProcess(args, 0, payload, b"")

    monkeypatch.setattr(subprocess, "run", fake_run)
    adb = AdbClient(Path("adb"), "s")
    assert adb.exec_out("screencap", "-p") == payload  # satır sonu dönüşümü yok
    with pytest.raises(DeviceUnavailable):
        adb.exec_out("fail")


def test_reconnect(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []

    def fake_run(args: list[str], **kwargs: Any) -> Any:
        calls.append(args[-1])
        if args[-1] == "wait-for-device":
            raise subprocess.TimeoutExpired(args, 30)
        return subprocess.CompletedProcess(args, 0, b"", b"")

    monkeypatch.setattr(subprocess, "run", fake_run)
    with pytest.raises(DeviceUnavailable, match="geri gelmedi"):
        AdbClient(Path("adb"), "emulator-5554").reconnect(timeout_s=30)
    assert calls == ["reconnect", "wait-for-device"]


def test_parse_devices_fixtures() -> None:
    [emu] = parse_devices(fixture("adb_devices_l_emulator.txt"))
    assert emu.serial == "emulator-5554"
    assert emu.online
    assert emu.is_emulator
    assert emu.properties["model"] == "sdk_gphone64_x86_64"
    mixed = parse_devices(fixture("adb_devices_l_mixed.txt"))
    assert [(d.serial, d.state) for d in mixed] == [
        ("emulator-5554", "device"),
        ("emulator-5556", "offline"),
        ("R58M40ABCDE", "unauthorized"),
        ("192.168.1.20:5555", "device"),
    ]
    assert not mixed[3].is_emulator
    assert parse_devices("") == []


def test_parse_version_and_install_codes() -> None:
    assert parse_adb_version(fixture("adb_version.txt")) == (36, 0, 2)
    assert parse_adb_version("garbage") is None
    expected = {
        "install_failed_update_incompatible.txt": "INSTALL_FAILED_UPDATE_INCOMPATIBLE",
        "install_failed_version_downgrade.txt": "INSTALL_FAILED_VERSION_DOWNGRADE",
        "install_failed_test_only.txt": "INSTALL_FAILED_TEST_ONLY",
        "install_failed_no_matching_abis.txt": "INSTALL_FAILED_NO_MATCHING_ABIS",
        "install_failed_older_sdk.txt": "INSTALL_FAILED_OLDER_SDK",
        "install_success.txt": None,
    }
    for name, code in expected.items():
        assert install_failure_code(fixture(name)) == code, name
        command = CompletedCommand(("adb",), 1, fixture(name), "", 0.0)
        if code:
            error = classify_error(command)
            assert isinstance(error, InstallFailed)
            assert error.code == code


def test_misc_helpers(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_run(args: list[str], **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        mapping = {"version": fixture("adb_version.txt"), "-l": fixture("adb_devices_l_emulator.txt")}
        return subprocess.CompletedProcess(args, 0, mapping.get(args[-1], "34\n").encode(), b"")

    monkeypatch.setattr(subprocess, "run", fake_run)
    adb = AdbClient(Path("adb"))
    assert adb.version() == (36, 0, 2)
    assert [d.serial for d in adb.list_devices()] == ["emulator-5554"]
    child = adb.for_serial("emulator-5554")
    assert child.serial == "emulator-5554"
    assert child.getprop("ro.build.version.sdk") == "34"
    assert CompletedCommand(("a",), 0, "out\n", "err\n", 0).output == "out\nerr"


class _Stuck(AdbClient):
    def __init__(self, hangs: int) -> None:
        super().__init__(Path("adb"), "emulator-5554")
        self.hangs = hangs
        self.timeouts: list[float | None] = []

    def run(self, *args: str, timeout_s: float | None = None, check: bool = True) -> CompletedCommand:
        self.timeouts.append(timeout_s)
        if len(self.timeouts) <= self.hangs:
            raise DriverTimeout("takıldı")
        return CompletedCommand(args, 0, "1\n", "", 0.0)


def test_stuck_query_is_repeated_once_but_commands_are_not() -> None:
    once = _Stuck(1)
    assert once.query("settings", "get", "system", "x", timeout_s=10).stdout == "1\n"
    assert once.timeouts == [3.0, 10]
    with pytest.raises(DriverTimeout):
        _Stuck(2).query("pidof", "com.x")
    command = _Stuck(1)  # durum değiştiren komut: zaman aşımı çalışmadığı anlamına gelmez
    with pytest.raises(DriverTimeout):
        command.shell("am", "broadcast", "-n", "com.x/.R", timeout_s=10)
    assert command.timeouts == [10]
