from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from aegis.cli.app import app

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
    result = runner.invoke(app, ["run", "--platform", "fake", "--artifact", str(artifact), "--app-id", "x"])
    assert result.exit_code == 3
    assert "--app-id" in result.output


def test_windows_requires_desktop_confirmation(tmp_path: Path) -> None:
    artifact = tmp_path / "app.exe"
    artifact.write_text("", encoding="utf-8")
    result = runner.invoke(app, ["run", "--platform", "windows", "--artifact", str(artifact)])
    assert result.exit_code == 4
    assert "block" in result.output.lower() or "Windows sürücüsü" in result.output


@pytest.mark.parametrize("flag", ["--allow-unisolated", "--allow-clear-data"])
def test_windows_flags_are_rejected_on_android(flag: str, tmp_path: Path) -> None:
    artifact = tmp_path / "model.yaml"
    artifact.write_text("{}", encoding="utf-8")
    result = runner.invoke(app, ["run", "--platform", "fake", "--artifact", str(artifact), flag])
    assert result.exit_code == 3
    assert "yalnızca --platform windows" in result.output


def test_windows_rejects_installer_artifact(tmp_path: Path) -> None:
    installer = tmp_path / "setup.msi"
    installer.write_bytes(b"installer")
    result = runner.invoke(app, ["run", "--platform", "windows", "--artifact", str(installer)])
    assert result.exit_code == 3
    assert "Kurucular" in result.output


def test_windows_agent_requires_explicit_confirmation(tmp_path: Path) -> None:
    result = runner.invoke(
        app,
        ["agent", "serve", "--driver", "windows", "--token-file", str(tmp_path / "token")],
    )
    assert result.exit_code == 3
    assert "--allow-unisolated gerekli" in result.output
