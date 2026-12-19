"""ADR 0045: Windows statik analiz kütüphaneleri isteğe bağlıdır (`--extra windows`);
`aegis` onlarsız açılmalı."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from aegis.cli.commands import run as run_cmd
from aegis.cli.commands.run import FailOn
from aegis.cli.commands.static import _static
from aegis.core.errors import ConfigError

LIBS = ("pefile", "dnfile", "olefile", "asn1crypto")


def test_cli_import_does_not_load_windows_static_libs() -> None:
    code = (
        "import sys, aegis.cli.app\n"
        f"loaded = [m for m in {LIBS!r} if m in sys.modules]\n"
        "assert not loaded, loaded\n"
    )
    subprocess.run([sys.executable, "-c", code], check=True)


def _hide(monkeypatch: pytest.MonkeyPatch, module: str) -> None:
    for name in list(sys.modules):
        if name == module or name.startswith(f"{module}.") or name.startswith("aegis.static.windows"):
            monkeypatch.delitem(sys.modules, name)
    monkeypatch.setitem(sys.modules, module, None)  # import → ModuleNotFoundError(name=module)


def test_load_windows_analyzer_returns_none_without_libs(monkeypatch: pytest.MonkeyPatch) -> None:
    _hide(monkeypatch, "olefile")
    assert run_cmd.load_windows_analyzer() is None


def test_static_windows_without_libs_is_config_error(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    exe = tmp_path / "app.exe"
    exe.write_bytes(b"MZ")
    _hide(monkeypatch, "pefile")
    with pytest.raises(ConfigError, match="--extra windows"):
        _static(exe, "auto", None, ("json",), None, False, None, tmp_path, FailOn.HIGH, None)
