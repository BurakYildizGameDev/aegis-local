"""(W11) Kısayoldan ve App Paths adından başlatma; gerçek `.lnk` ve kayıt `win-kurulum.yml` ile sınanır."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from aegis.cli.commands.run import _windows_artifact
from aegis.core.errors import ConfigError
from aegis.drivers.windows import process, shortcut
from aegis.drivers.windows.process import resolve_launch


def _shell(monkeypatch: pytest.MonkeyPatch, target: str, cwd: str = "", code: int = 0) -> None:
    data = json.dumps({"target": target, "args": "", "cwd": cwd})
    monkeypatch.setattr(shortcut.win32, "require_windows", lambda _what: None)
    monkeypatch.setattr(shortcut, "run_powershell", lambda _script, **_values: (code, data))


def test_shortcut_gives_program_and_folder(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    exe = tmp_path / "Demo.exe"
    exe.touch()
    _shell(monkeypatch, str(exe), str(tmp_path))
    assert shortcut.read_shortcut(tmp_path / "a.lnk") == shortcut.Shortcut(exe, (), tmp_path)
    _shell(monkeypatch, str(exe), str(tmp_path / "yok"))
    assert shortcut.read_shortcut(tmp_path / "a.lnk").cwd is None


@pytest.mark.parametrize("target", ["", "C:\\Belge.txt", "C:\\Windows\\Installer\\{A}\\simge.exe"])
def test_shortcut_without_a_program_is_refused(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, target: str
) -> None:
    _shell(monkeypatch, target)
    with pytest.raises(ConfigError, match=r"\.exe"):
        shortcut.read_shortcut(tmp_path / "a.lnk")
    _shell(monkeypatch, target, code=1)
    with pytest.raises(ConfigError, match="okunamadı"):
        shortcut.read_shortcut(tmp_path / "a.lnk")


def test_shortcut_becomes_launch_plan(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    link = shortcut.Shortcut(tmp_path / "Demo.exe", ("--dil", "tr"), tmp_path)
    monkeypatch.setattr(process, "read_shortcut", lambda _path: link)
    plan = resolve_launch(tmp_path / "a.lnk", None, "exe")
    assert (plan.kind, plan.exe, plan.app_name) == ("installed", link.exe, "Demo")
    assert (plan.args, plan.cwd) == (link.args, tmp_path)
    with pytest.raises(ConfigError):
        resolve_launch(tmp_path / "a.lnk", "x", "exe")


def test_program_name_needs_shell_launch(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr("aegis.cli.commands.run.find_app_path", lambda name: tmp_path / name)
    assert _windows_artifact(Path("demo.exe"), "shell", remote=False) == tmp_path / "demo.exe"
    for launch, remote in (("exe", False), ("shell", True)):
        with pytest.raises(ConfigError):
            _windows_artifact(Path("demo.exe"), launch, remote=remote)
    link = tmp_path / "a.lnk"
    link.touch()
    assert _windows_artifact(link, "exe", remote=False) == link
    with pytest.raises(ConfigError, match="uzak"):
        _windows_artifact(link, "exe", remote=True)
