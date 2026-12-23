"""(W11) MSI/MSIX kurma ve kaldırma: Windows çağrıları sahte, günlük satırları gerçek kurulumdan."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path, PureWindowsPath
from typing import Any

import pytest

from aegis.core.clock import FakeClock
from aegis.core.config import RunConfig
from aegis.core.errors import ConfigError, InstallFailed
from aegis.core.models import AppInfo, Platform, TargetSpec
from aegis.drivers.windows import driver as driver_mod
from aegis.drivers.windows import installer
from aegis.drivers.windows.driver import WindowsDriver
from aegis.drivers.windows.package_record import PackageRecord, pending_package
from aegis.drivers.windows.process import LaunchPlan

PRODUCT = "{9D7F5D6F-A48A-4350-A070-A2FB9301A852}"
PREFIX = "MSI (s) (D8:CC) [23:58:57:894]: Executing op: "


def _log(folder: str, *names: str) -> str:
    lines = [f"{PREFIX}SetTargetFolder(Folder=23\\Kısayollar\\)", f"{PREFIX}SetTargetFolder(Folder={folder})"]
    lines += [
        f"{PREFIX}FileCopy(SourceName=aapydcy-.dll|{n},SourceCabKey=fil_1,DestName={n},Attributes=512,"
        "FileSize=20776,PerTick=65536,,VerifyMedia=1,,,,,CheckCRC=0)"
        for n in names
    ]
    return "\n".join(lines)


def test_msi_log_gives_installed_files() -> None:
    files = installer.msi_files(_log("C:\\Users\\a\\Uygulama, 2\\", "Demo.exe", "a,b.dll", "createdump.exe"))
    folder = PureWindowsPath("C:\\Users\\a\\Uygulama, 2")
    assert files == [folder / "Demo.exe", folder / "a,b.dll", folder / "createdump.exe"]
    assert installer.pick_exe(files, None) == folder / "Demo.exe"  # çalışma zamanı yardımcısı aday değil


def test_program_is_chosen_with_app_id() -> None:
    files = [PureWindowsPath("C:\\P\\Bir.exe"), PureWindowsPath("C:\\P\\bin\\Iki.exe")]
    assert installer.pick_exe(files, "bin/iki.exe") == files[1]
    with pytest.raises(ConfigError, match=r"Bir\.exe, Iki\.exe"):
        installer.pick_exe(files, None)


def _msi(monkeypatch: pytest.MonkeyPatch, code: int, *names: str, present: bool = False) -> list[str]:
    calls: list[str] = []
    state = {"present": present}

    def msiexec(verb: str, target: str, log: Path) -> int:
        calls.append(f"{verb} {target if verb == '/x' else Path(target).name}")
        if verb == "/i":
            log.write_text(_log(f"{log.parent}\\", *names), encoding="utf-16")
            for name in names:
                (log.parent / name).touch()
        if code in installer.MSI_OK:
            state["present"] = verb == "/i"
        return code

    monkeypatch.setattr(installer, "require_windows", lambda _what: None)
    monkeypatch.setattr(installer, "_msi_codes", lambda _path: (PRODUCT, ""))
    monkeypatch.setattr(installer, "_msi_present", lambda _product, _upgrade: state["present"])
    monkeypatch.setattr(installer, "_msiexec", msiexec)
    return calls


def test_failed_or_existing_msi_is_not_removed(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    calls = _msi(monkeypatch, 1925)
    with pytest.raises(InstallFailed, match="yönetici hakkı"):
        installer.install(tmp_path / "a.msi", None, tmp_path / "log")
    assert calls == ["/i a.msi"]
    assert not pending_package(tmp_path / "log" / "paket.json")
    calls = _msi(monkeypatch, 0, "Demo.exe", present=True)
    with pytest.raises(InstallFailed, match="zaten kurulu"):
        installer.install(tmp_path / "a.msi", None, tmp_path / "log")
    assert calls == []


def test_msi_without_a_single_program_is_removed_again(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    calls = _msi(monkeypatch, 0)
    with pytest.raises(ConfigError, match="yok"):
        installer.install(tmp_path / "a.msi", None, tmp_path / "log")
    assert calls == ["/i a.msi", f"/x {PRODUCT}"]


def test_package_left_by_a_killed_run_is_found_and_removed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    calls = _msi(monkeypatch, 0, "Demo.exe")
    program = tmp_path / "log" / "Demo.exe"  # Linux yolu Windows'ta mutlak sayılmaz
    monkeypatch.setattr(installer, "pick_exe", lambda _files, _app_id: program)
    installer.install(tmp_path / "a.msi", None, tmp_path / "log")
    record = tmp_path / "log" / "paket.json"
    assert pending_package(record)  # araç burada öldürüldü
    assert installer.uninstall_recorded(record)
    assert calls == ["/i a.msi", f"/x {PRODUCT}"]
    assert not pending_package(record)
    assert not installer.uninstall_recorded(record)
    assert len(calls) == 2


def test_record_is_written_before_the_installer_starts(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _msi(monkeypatch, 0)

    def killed(_verb: str, _target: str, _log: Path) -> int:
        raise KeyboardInterrupt

    monkeypatch.setattr(installer, "_msiexec", killed)
    with pytest.raises(KeyboardInterrupt):
        installer.install(tmp_path / "a.msi", None, tmp_path / "log")
    record = tmp_path / "log" / "paket.json"
    assert pending_package(record)
    assert not installer.uninstall_recorded(record)  # makinede yok: yalnız kayıt kapanır
    assert not pending_package(record)


def test_tampered_record_never_reaches_msiexec(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    calls = _msi(monkeypatch, 0, present=True)
    record = tmp_path / "paket.json"
    record.write_text('{"kind": "msi", "id": "x\\" /i kotu.msi", "artifact": "a"}', encoding="utf-8")
    assert pending_package(record)
    with pytest.raises(InstallFailed, match="okunamadı"):
        installer.uninstall_recorded(record)
    assert calls == []


def test_other_version_installed_later_is_kept(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    scripts: list[str] = []

    def powershell(script: str, **_values: str) -> tuple[int, str]:
        scripts.append(script)
        return 0, json.dumps([{"full": "Aegis.Demo_2_x", "family": "f", "folder": "C:\\W", "apps": ["App"]}])

    monkeypatch.setattr(installer, "require_windows", lambda _what: None)
    monkeypatch.setattr(installer, "_powershell", powershell)
    record = tmp_path / "paket.json"
    PackageRecord(kind="msix", id="Aegis.Demo", full_name="Aegis.Demo_1_x", artifact="a").save(record)
    assert not installer.uninstall_recorded(record)
    assert not any(s.startswith("Remove") for s in scripts)


def _package(path: Path, body: str) -> Path:
    with zipfile.ZipFile(path, "w") as package:
        package.writestr("AppxManifest.xml", body)
    return path


MANIFEST = '<Package xmlns="urn:x"><Identity Name="Aegis.Demo" Publisher="CN=x" Version="1.0.0.0"/></Package>'


def test_msix_is_installed_and_removed(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    scripts: list[tuple[str, dict[str, str]]] = []
    state = {"installed": False}

    def powershell(script: str, **values: str) -> tuple[int, str]:
        scripts.append((script.split()[0], values))
        if script.startswith("Add-AppxPackage"):
            state["installed"] = True
        elif script.startswith("Remove-AppxPackage"):
            state["installed"] = False
        elif state["installed"]:
            item = {"full": "Aegis.Demo_1_x", "family": "Aegis.Demo_x", "folder": "C:\\W", "apps": ["App"]}
            return 0, json.dumps([item])
        return 0, "[]"

    monkeypatch.setattr(installer, "require_windows", lambda _what: None)
    monkeypatch.setattr(installer, "_powershell", powershell)
    artifact = _package(tmp_path / "a.msix", MANIFEST)
    package = installer.install(artifact, None, tmp_path / "log")
    assert (package.plan.kind, package.plan.aumid) == ("aumid", "Aegis.Demo_x!App")
    assert package.plan.package_family == "Aegis.Demo_x"
    package.uninstall()
    assert scripts[-1] == ("Remove-AppxPackage", {"AEGIS_PKG": "Aegis.Demo_1_x"})
    with pytest.raises(ConfigError, match="App"):
        installer.install(artifact, "Baska", tmp_path / "log")
    assert not state["installed"]


def test_untrusted_msix_says_what_to_do(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    def powershell(script: str, **_values: str) -> tuple[int, str]:
        return (1, "HRESULT: 0x800B0109") if script.startswith("Add") else (0, "[]")

    monkeypatch.setattr(installer, "require_windows", lambda _what: None)
    monkeypatch.setattr(installer, "_powershell", powershell)
    with pytest.raises(InstallFailed, match="Güvenilen Kişiler"):
        installer.install(_package(tmp_path / "a.msix", MANIFEST), None, tmp_path / "log")


def test_package_identity_rejects_bad_manifests(tmp_path: Path) -> None:
    for body in ("<!DOCTYPE x><Package/>", "<Package/>", "bozuk", MANIFEST.replace("Aegis.Demo", "a; calc")):
        with pytest.raises(InstallFailed):
            installer.package_identity(_package(tmp_path / "a.msix", body))


def test_driver_removes_only_its_own_package(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    removed: list[bool] = []
    exe = tmp_path / "demo.exe"
    plan = LaunchPlan("installed", exe, None, exe, None, "demo", None)
    package = installer.InstalledPackage(plan, lambda: removed.append(True))
    monkeypatch.setattr(installer, "install", lambda *_args: package)
    monkeypatch.setattr(driver_mod.win32, "set_dpi_awareness", lambda: None)
    artifact = tmp_path / "a.msi"
    artifact.touch()
    target = TargetSpec(artifact_path=artifact, platform=Platform.WINDOWS)

    def driver(**kwargs: Any) -> WindowsDriver:
        return WindowsDriver(RunConfig(), FakeClock(), tmp_path / "run", allow_unisolated=True, **kwargs)

    with pytest.raises(ConfigError, match="--allow-install"):
        driver().setup(target, None)
    drv = driver(allow_install=True)
    seen: list[LaunchPlan] = []

    def ready(launch_plan: LaunchPlan) -> AppInfo:
        seen.append(launch_plan)
        return AppInfo(app_id="demo", version_name=None, launcher_entry="demo.exe")

    monkeypatch.setattr(drv, "_setup_plan", ready)
    drv.setup(target, None)
    assert seen == [plan]
    assert removed == []
    drv.teardown()
    assert removed == [True]

    broken = driver(allow_install=True)

    def fail(_plan: LaunchPlan) -> AppInfo:
        raise InstallFailed("açık örnek var")

    monkeypatch.setattr(broken, "_setup_plan", fail)
    with pytest.raises(InstallFailed):
        broken.setup(target, None)
    assert removed == [True, True]
