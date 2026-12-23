from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from aegis.cli.app import app
from aegis.cli.commands import doctor as doctor_cmd
from aegis.drivers.windows.package_record import PackageRecord
from aegis.drivers.windows.wer import REG_DWORD, Hive, WindowsRegistryGuard

runner = CliRunner()


def test_windows_doctor_lists_unrestored_runs(tmp_path: Path) -> None:
    run = tmp_path / "old-run"
    run.mkdir()
    (run / "windows_state_guard.json").write_text(
        '{"entries": [{"seq": 1}], "restored": false}', encoding="utf-8"
    )
    result = runner.invoke(app, ["doctor", "--platform", "windows", "--reports", str(tmp_path)])
    assert result.exit_code == 4
    assert str(run) in result.output
    assert f"aegis doctor --restore {run}" in result.output

    (run / "windows_state_guard.json").write_text(
        '{"entries": [{"seq": 1}], "restored": true}', encoding="utf-8"
    )
    clean = runner.invoke(app, ["doctor", "--platform", "windows", "--reports", str(tmp_path)])
    assert clean.exit_code == 0


def test_windows_guard_restore_requires_windows(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    run = tmp_path / "old-run"
    run.mkdir()
    (run / "windows_state_guard.json").write_text('{"entries": [], "restored": false}', encoding="utf-8")
    monkeypatch.setattr(doctor_cmd.win32, "IS_WINDOWS", False)
    result = runner.invoke(app, ["doctor", "--restore", str(run)])
    assert result.exit_code == 3
    assert "yalnızca Windows'ta" in result.output
    check = runner.invoke(app, ["doctor", "--check-clean", str(run)])
    assert check.exit_code == 3


def test_windows_doctor_restore_and_clean_with_backend(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    class Backend:
        def __init__(self) -> None:
            self.value: tuple[object, int] | None = (0, REG_DWORD)

        def key_exists(self, hive: Hive, path: str) -> bool:
            return True

        def get_value(self, hive: Hive, path: str, name: str) -> tuple[Any, int] | None:
            return self.value

        def set_value(self, hive: Hive, path: str, name: str, value: Any, reg_type: int) -> None:
            self.value = (value, reg_type)

        def delete_value(self, hive: Hive, path: str, name: str) -> None:
            self.value = None

        def delete_key(self, hive: Hive, path: str) -> None:
            pass

    run = tmp_path / "old-run"
    run.mkdir()
    backend = Backend()
    guard = WindowsRegistryGuard(run / "windows_state_guard.json", backend=backend)
    guard.suppress_wer_ui()
    monkeypatch.setattr(doctor_cmd.win32, "IS_WINDOWS", True)
    load_guard = WindowsRegistryGuard.load
    monkeypatch.setattr(
        doctor_cmd.WindowsRegistryGuard,
        "load",
        classmethod(lambda cls, path: load_guard(path, backend=backend)),
    )
    dirty = runner.invoke(app, ["doctor", "--check-clean", str(run)])
    assert dirty.exit_code == 1, dirty.output
    assert "TEMİZ DEĞİL" in dirty.output
    result = runner.invoke(app, ["doctor", "--restore", str(run)])
    assert result.exit_code == 0, result.output
    assert "Windows ayarları temiz" in result.output


def test_doctor_finds_and_removes_a_leftover_package(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    run = tmp_path / "old-run"
    record = run / "kurulum" / "paket.json"
    PackageRecord(kind="msix", id="Aegis.Demo", artifact="a.msix").save(record)
    listed = runner.invoke(app, ["doctor", "--platform", "windows", "--reports", str(tmp_path)])
    assert listed.exit_code == 4
    assert f"aegis doctor --restore {run}" in listed.output

    removed: list[Path] = []
    monkeypatch.setattr(doctor_cmd.win32, "IS_WINDOWS", True)
    monkeypatch.setattr(doctor_cmd, "uninstall_recorded", lambda path: bool(removed.append(path)) or True)
    assert runner.invoke(app, ["doctor", "--check-clean", str(run)]).exit_code == 1
    result = runner.invoke(app, ["doctor", "--restore", str(run)])
    assert result.exit_code == 0, result.output
    assert "paket kaldırıldı" in result.output
    assert removed == [record]
