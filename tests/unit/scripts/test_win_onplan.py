from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

YOL = Path(__file__).parents[3] / "scripts" / "ci" / "win_onplan.py"


@pytest.fixture
def mod(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    spec = importlib.util.spec_from_file_location("win_onplan", YOL)
    assert spec is not None
    assert spec.loader is not None
    modul = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modul)
    monkeypatch.setattr(modul.time, "sleep", lambda _s: None)
    return modul


@pytest.mark.parametrize(
    ("on_planlar", "kod", "esc"),
    [
        (["explorer.exe"], 0, 0),  # panel yoksa tuş gönderilmez
        (["SearchHost.exe", "explorer.exe"], 0, 1),
        (["SearchHost.exe", "StartMenuExperienceHost.exe", ""], 0, 2),
        (["SearchHost.exe"] * 6, 1, 5),  # kapanmıyorsa iş kırmızı olur, sessizce %33 vermez
    ],
)
def test_panel_kapanana_dek_esc(
    mod: ModuleType, monkeypatch: pytest.MonkeyPatch, on_planlar: list[str], kod: int, esc: int
) -> None:
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    gonderilen: list[object] = []
    sira = iter(on_planlar)
    monkeypatch.setattr(mod, "on_plan", lambda: next(sira))
    monkeypatch.setattr(mod.win32, "send_key_events", gonderilen.append)
    assert mod.main() == kod
    assert len(gonderilen) == esc


def test_ci_disinda_tus_gondermez(mod: ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    monkeypatch.setattr(mod.win32, "send_key_events", lambda _e: pytest.fail("tuş gönderildi"))
    assert mod.main() == 2


def test_utf8_olmayan_konsolda_dusmez() -> None:
    """ARM sürücü testleri, betik cp1252 konsola "açık" yazamadığı için hiç başlamadı."""
    env = {**os.environ, "PYTHONIOENCODING": "cp1252", "PYTHONUTF8": "0"}
    env.pop("GITHUB_ACTIONS", None)
    sonuc = subprocess.run([sys.executable, str(YOL)], env=env, capture_output=True, check=False)
    assert sonuc.returncode == 2
    assert "Yalnız GitHub Actions" in sonuc.stderr.decode("utf-8")
