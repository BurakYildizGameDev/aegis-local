"""A13.4 (ADR 0031): CA'nın yalnızca hedef uygulamaya sistem CA'sı gibi gösterilmesi."""

from __future__ import annotations

import io
import json
import os
import subprocess
from pathlib import Path
from typing import Any

import pytest

from aegis.core.errors import DriverError
from aegis.drivers.android import system_ca
from aegis.drivers.android.adb import CompletedCommand
from aegis.drivers.android.device_state import CA_MOUNT, DeviceStateGuard, unrestored_guard
from aegis.drivers.android.system_ca import SystemCa, subject_hash_old

from .fakes import FakeAdb, done

STORE = "/apex/com.android.conscrypt/cacerts"


class FakeProcess:
    def __init__(self, output: str) -> None:
        self.stdout = io.BytesIO(output.encode())
        self.rc: int | None = None

    def poll(self) -> int | None:
        return self.rc

    def kill(self) -> None:
        self.rc = -9

    def wait(self, timeout: float | None = None) -> int:
        return self.rc or 0


class RootAdb(FakeAdb):
    """`su 0` çalışan cihaz: bellekteki CA klasörünün varlığını tutar."""

    def __init__(self, outputs: list[str] | None = None, root: bool = True) -> None:
        super().__init__()
        self.mounted = False
        self.stuck = False
        self.outputs = outputs or ["ready\n"]
        self.streams: list[tuple[str, ...]] = []
        self.shell_handler = self._root if root else lambda argv: done("", 1, "su: inaccessible")

    def _root(self, argv: list[str]) -> CompletedCommand | None:
        if argv[:2] != ["su", "0"]:
            return None
        if argv[2] == "id":
            return done("0\n")
        script = argv[4]
        if "mount -t tmpfs" in script:
            self.mounted = True
            return done(STORE + "\n")
        if script.startswith("umount"):
            self.mounted = self.stuck
        if script.startswith("[ -e"):
            return done("var\n" if self.mounted else "", 0 if self.mounted else 1)
        return done()

    def popen_stream(self, *argv: str) -> subprocess.Popen[bytes]:
        self.streams.append(argv)
        process: Any = FakeProcess(self.outputs.pop(0))
        return process


@pytest.fixture
def ca_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(system_ca, "subject_hash_old", lambda pem: "c8750f0d")
    path = tmp_path / "ca.pem"
    path.write_text("-----BEGIN CERTIFICATE-----\nAAAA\n-----END CERTIFICATE-----\n", encoding="ascii")
    return path


def make_guard(tmp_path: Path, adb: FakeAdb) -> DeviceStateGuard:
    return DeviceStateGuard.create(adb, tmp_path / "guard.json", "run1", "emulator-5554", "2026-12-13T00:00Z")


def test_store_is_recorded_before_it_is_created_and_removed_on_restore(tmp_path: Path, ca_file: Path) -> None:
    adb = RootAdb()
    guard = make_guard(tmp_path, adb)
    ca = SystemCa(adb, guard, ca_file)
    ca.start(10282)
    assert ca.alive
    saved = json.loads(guard.path.read_text(encoding="utf-8"))["entries"]
    assert [(e["kind"], e["key"], e["restored"]) for e in saved] == [("ca_mount", CA_MOUNT, False)]
    assert unrestored_guard(guard.path)
    assert not guard.is_clean()
    assert adb.streams[0][-2:] == ("10282", STORE)  # izleyici yalnızca bu uid'ye bakar

    ca.stop_watcher()
    assert not ca.alive
    assert guard.restore_all() == []
    assert guard.is_clean()
    assert not adb.mounted


def test_guard_survives_a_crash_while_preparing(tmp_path: Path, ca_file: Path) -> None:
    adb = RootAdb()
    guard = make_guard(tmp_path, adb)
    adb.fail_on = lambda args: DriverError("koptu") if "mount -t tmpfs" in args[-1] else None
    with pytest.raises(DriverError, match="koptu"):
        SystemCa(adb, guard, ca_file).start(1)
    adb.fail_on = None
    adb.mounted = True  # yarım kalmış kurulum
    assert DeviceStateGuard.load(adb, guard.path).restore_all() == []
    assert not adb.mounted


def test_leftover_mount_is_removed_first_and_failure_is_reported(tmp_path: Path, ca_file: Path) -> None:
    adb = RootAdb()
    adb.mounted = True
    SystemCa(adb, make_guard(tmp_path, adb), ca_file).start(1)
    scripts = [c[-1] for c in adb.calls if c[0] == "shell"]
    removed = next(i for i, s in enumerate(scripts) if "umount" in s)
    assert removed < next(i for i, s in enumerate(scripts) if "mount -t tmpfs" in s)

    guard = make_guard(tmp_path, adb)
    guard.data.entries.clear()
    adb.stuck = False
    guard.record_ca_mount()
    adb.mounted = adb.stuck = True
    errors = guard.restore_all()
    assert len(errors) == 1
    assert "kaldırılamadı" in errors[0].error


def test_restart_for_new_uid_keeps_the_store(tmp_path: Path, ca_file: Path) -> None:
    adb = RootAdb(["ready\n", "ready\n"])
    ca = SystemCa(adb, make_guard(tmp_path, adb), ca_file)
    ca.start(10282)
    ca.start(10283)  # yeniden kurulum uid'yi değiştirir
    assert [s[-2] for s in adb.streams] == ["10282", "10283"]
    assert sum("mount -t tmpfs" in c[-1] for c in adb.calls) == 1


def test_notices_report_first_success_every_failure_and_death(tmp_path: Path, ca_file: Path) -> None:
    adb = RootAdb(["ok 11\nready\nok 12\nfail 13 izin yok\n"])
    ca = SystemCa(adb, make_guard(tmp_path, adb), ca_file)
    ca.start(1)
    seen: list[dict[str, Any]] = []
    while not any(n["name"] == "ca_watcher_stopped" for n in seen):
        seen += ca.notices()
    assert sorted(n["name"] for n in seen) == ["ca_injected", "ca_injection_failed", "ca_watcher_stopped"]
    assert next(n for n in seen if n["name"] == "ca_injection_failed")["error"] == "13 izin yok"


@pytest.mark.skipif(os.name == "nt", reason="POSIX kabuğu gerekir (cihazdaki betik)")
def test_only_the_uid_field_selects_a_process() -> None:
    def match(line: str) -> str:
        script = system_ca._MATCH + 'match "$1" "$2"'
        return subprocess.run(
            ["sh", "-c", script, "sh", line, "10282"], capture_output=True, text=True
        ).stdout

    assert match("[0,9602,10282,com.aegis.target,next-top-activity,{x/y}]") == "9602\n"
    assert match("[0,10282,10050,com.other,service,{x/y}]") == ""  # PID'si hedefin uid'sine eşit
    assert match("[0,9602,102820,com.other,service,{x/y}]") == ""


def test_watcher_that_does_not_start_is_an_error(tmp_path: Path, ca_file: Path) -> None:
    adb = RootAdb(["sh: nsenter: not found\n"])
    with pytest.raises(DriverError, match="nsenter: not found"):
        SystemCa(adb, make_guard(tmp_path, adb), ca_file).start(1)


def test_device_without_root_is_explained() -> None:
    with pytest.raises(DriverError, match=r"root'lu emülatör.*debug_overrides"):
        SystemCa.check_root(RootAdb(root=False))
    SystemCa.check_root(RootAdb())


def test_subject_hash_matches_openssl() -> None:
    """Beklenen değer `openssl x509 -subject_hash_old` çıktısıdır."""
    pytest.importorskip("cryptography")
    pem = Path(__file__).resolve().parents[2] / "fixtures" / "android" / "hash_ca.pem"
    assert subject_hash_old(pem.read_bytes()) == pem.with_suffix(".hash").read_text().strip()
