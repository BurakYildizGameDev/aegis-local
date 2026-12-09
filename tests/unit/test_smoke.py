"""A0 duman testleri: paket kurulu, sürüm tek kaynaktan, CLI çalışıyor."""

import subprocess
import sys
from importlib.metadata import version

from typer.testing import CliRunner

import aegis
from aegis.cli.app import app


def test_version_single_source() -> None:
    assert version("aegis-local") == aegis.__version__


def test_cli_version_flag() -> None:
    result = CliRunner().invoke(app, ["--version"])
    assert result.exit_code == 0
    assert result.output.strip() == f"aegis {aegis.__version__}"


def test_cli_without_args_shows_help() -> None:
    result = CliRunner().invoke(app, [])
    assert "AegisLocal" in result.output


def test_python_dash_m_entrypoint() -> None:
    out = subprocess.run(
        [sys.executable, "-m", "aegis", "--version"],
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )
    assert out.stdout.strip() == f"aegis {aegis.__version__}"
