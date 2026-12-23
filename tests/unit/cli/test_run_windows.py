from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from aegis.cli.app import app
from aegis.cli.commands import run as run_cmd
from aegis.core.models import (
    Capability,
    DeviceInfo,
    Platform,
    PreflightCheck,
    PreflightReport,
    TargetSpec,
)
from aegis.drivers.windows.driver import WindowsDriver

runner = CliRunner()


def test_windows_rejects_invalid_artifact(tmp_path: Path) -> None:
    artifact = tmp_path / "app.txt"
    artifact.write_text("x", encoding="utf-8")
    result = runner.invoke(
        app,
        ["run", "--platform", "windows", "--artifact", str(artifact), "--out", str(tmp_path / "reports")],
    )
    assert result.exit_code == 3
    assert "--artifact: Windows" in result.output


def test_app_id_is_only_valid_for_windows(tmp_path: Path) -> None:
    artifact = tmp_path / "model.yaml"
    artifact.write_text("{}", encoding="utf-8")
    result = runner.invoke(
        app,
        [
            "run",
            "--platform",
            "fake",
            "--artifact",
            str(artifact),
            "--app-id",
            "x",
            "--out",
            str(tmp_path / "reports"),
        ],
    )
    assert result.exit_code == 3
    assert "--app-id" in result.output


def test_windows_requires_desktop_confirmation(tmp_path: Path) -> None:
    artifact = tmp_path / "app.exe"
    artifact.write_text("", encoding="utf-8")
    result = runner.invoke(
        app, ["run", "--platform", "windows", "--artifact", str(artifact), "--out", str(tmp_path / "reports")]
    )
    assert result.exit_code == 4
    assert "block" in result.output.lower() or "Windows sürücüsü" in result.output


@pytest.mark.parametrize("platform_name", ["fake", "android"])
@pytest.mark.parametrize("flag", ["--allow-unisolated", "--allow-clear-data"])
def test_windows_flags_are_rejected_on_non_windows(platform_name: str, flag: str, tmp_path: Path) -> None:
    artifact = tmp_path / ("app.apk" if platform_name == "android" else "model.yaml")
    artifact.write_bytes(b"PK\x03\x04")
    result = runner.invoke(
        app,
        [
            "run",
            "--platform",
            platform_name,
            "--artifact",
            str(artifact),
            flag,
            "--out",
            str(tmp_path / "reports"),
        ],
    )
    assert result.exit_code == 3
    assert "yalnızca --platform windows" in result.output


def test_windows_run_passes_flags_manifest_and_omitted_app_id(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    app_dir = tmp_path / "portable"
    app_dir.mkdir()
    (app_dir / "DemoApp.exe").write_bytes(b"MZ")
    out_dir = tmp_path / "reports"

    driver_calls: list[dict[str, Any]] = []
    targets: list[TargetSpec] = []

    class StubWindowsDriver(WindowsDriver):
        def __init__(
            self,
            config: Any,
            clock: Any,
            work_dir: Path,
            *,
            allow_unisolated: bool = False,
            allow_clear_data: bool = False,
            allow_install: bool = False,
            target_exe: Path | None = None,
            launch_plan: Any = None,
            unrestored_runs: Any = (),
        ) -> None:
            super().__init__(
                config,
                clock,
                work_dir,
                allow_unisolated=allow_unisolated,
                allow_clear_data=allow_clear_data,
                allow_install=allow_install,
                target_exe=target_exe,
                launch_plan=launch_plan,
                unrestored_runs=unrestored_runs,
            )
            driver_calls.append(
                {
                    "allow_unisolated": self.allow_unisolated,
                    "allow_clear_data": self.allow_clear_data,
                    "target_exe": self.target_exe,
                    "launch_kind": launch_plan.kind if launch_plan is not None else None,
                    "supports_clear_data": self.supports(Capability.RESET_CLEAR_DATA),
                    "unrestored_runs": tuple(unrestored_runs),
                }
            )

        def preflight(self) -> PreflightReport:
            return PreflightReport(
                checks=(PreflightCheck(name="stub", ok=False, severity="blocker", detail="stop"),)
            )

        def device_info(self) -> DeviceInfo:
            return DeviceInfo(platform=Platform.WINDOWS, name="win-stub")

        def teardown(self) -> None:
            return None

    class SpyOrchestrator(run_cmd.Orchestrator):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            targets.append(kwargs["target"])
            super().__init__(*args, **kwargs)

    monkeypatch.setattr(run_cmd, "WindowsDriver", StubWindowsDriver)
    monkeypatch.setattr(run_cmd, "Orchestrator", SpyOrchestrator)
    old_run = out_dir / "old-run"
    old_run.mkdir(parents=True)
    (old_run / "events.jsonl").write_text('{"kind":"run_started"}\n', encoding="utf-8")
    (old_run / "windows_state_guard.json").write_text(
        '{"entries": [{"seq": 1}], "restored": false}', encoding="utf-8"
    )

    result = runner.invoke(
        app,
        [
            "run",
            "--platform",
            "windows",
            "--artifact",
            str(app_dir),
            "--allow-unisolated",
            "--allow-clear-data",
            "--out",
            str(out_dir),
        ],
    )
    assert result.exit_code == 4
    assert driver_calls == [
        {
            "allow_unisolated": True,
            "allow_clear_data": True,
            "target_exe": (app_dir / "DemoApp.exe").resolve(),
            "launch_kind": "portable",
            "supports_clear_data": True,
            "unrestored_runs": (old_run,),
        }
    ]
    assert len(targets) == 1
    assert targets[0].app_id is None

    manifests = list(out_dir.rglob("run.json"))
    assert len(manifests) == 1
    manifest = json.loads(manifests[0].read_text(encoding="utf-8"))
    assert manifest["device"] == "windows-local"
    assert manifest["isolation"] == "none"


def test_windows_rejects_installer_artifact(tmp_path: Path) -> None:
    installer = tmp_path / "setup.msi"
    installer.write_bytes(b"installer")
    result = runner.invoke(
        app,
        ["run", "--platform", "windows", "--artifact", str(installer), "--out", str(tmp_path / "reports")],
    )
    assert result.exit_code == 3
    assert "--allow-install" in result.output


def test_windows_installer_rejected_before_driver_on_non_windows(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    installer = tmp_path / "x.msi"
    installer.write_bytes(b"fake-msi")
    monkeypatch.setattr("aegis.drivers.windows.win32.IS_WINDOWS", False)

    def unexpected_driver(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("Kurucu dosyada sürücü başlatılmamalıydı")

    monkeypatch.setattr(run_cmd, "WindowsDriver", unexpected_driver)
    result = runner.invoke(
        app,
        [
            "run",
            "--platform",
            "windows",
            "--artifact",
            str(installer),
            "--allow-unisolated",
            "--out",
            str(tmp_path / "reports"),
        ],
    )
    assert result.exit_code == 3
    assert "W-K1" in result.output
    assert "--allow-install" in result.output


def test_windows_agent_requires_explicit_confirmation(tmp_path: Path) -> None:
    result = runner.invoke(
        app,
        ["agent", "serve", "--driver", "windows", "--token-file", str(tmp_path / "token")],
    )
    assert result.exit_code == 3
    assert "--allow-unisolated gerekli" in result.output
