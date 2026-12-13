"""A0 duman testleri: paket kurulu, sürüm tek kaynaktan, CLI çalışıyor."""

import os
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


def test_output_survives_narrow_codepage() -> None:
    """Çıktı boruya gidince Windows yerel kod sayfasını kullanır; `→` komutu yarıda kesmemeli."""
    code = (
        "import typer; from aegis.cli import app as cli; "
        "cli.app = lambda: typer.echo('a \\u2192 b'); cli.main()"
    )
    env = {**os.environ, "PYTHONIOENCODING": "cp1254"}
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, env=env, timeout=60, check=True)
    assert out.stdout.strip() == b"a ? b"
