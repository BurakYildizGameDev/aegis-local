from __future__ import annotations

from pathlib import Path

from typer.testing import CliRunner

from aegis.cli.app import app

runner = CliRunner()


def test_windows_rejects_invalid_artifact(tmp_path: Path) -> None:
    artifact = tmp_path / "app.txt"
    artifact.write_text("x", encoding="utf-8")
    result = runner.invoke(app, ["run", "--platform", "windows", "--artifact", str(artifact)])
    assert result.exit_code == 3
    assert "--artifact: Windows" in result.output


def test_app_id_is_only_valid_for_windows(tmp_path: Path) -> None:
    artifact = tmp_path / "model.yaml"
    artifact.write_text("{}", encoding="utf-8")
    result = runner.invoke(app, ["run", "--platform", "fake", "--artifact", str(artifact), "--app-id", "x"])
    assert result.exit_code == 3
    assert "--app-id" in result.output


def test_valid_windows_artifact_stops_at_w4(tmp_path: Path) -> None:
    artifact = tmp_path / "app.exe"
    artifact.write_text("", encoding="utf-8")
    result = runner.invoke(app, ["run", "--platform", "windows", "--artifact", str(artifact)])
    assert result.exit_code == 3
    assert "W4" in result.output
