"""Windows tespit matrisi betiği (W-Faz 10): üç koşunun birleşimi, negatifler ve kabul kararı."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "win_matrix.py"
WIN = [
    ("STAB-CRASH-001", "System.ArgumentException"),
    ("STAB-CRASH-002", "Native çökme (0xC0000005)"),
    ("STAB-ANR-001", "Uygulama yanıt vermiyor (mainForm)"),
    ("PERF-HANDLE-001", "GDI nesnesi sızıntısı olası"),
    ("PRIV-STORE-001", "login_draft.json"),
    ("PRIV-STORE-001", "HKCU (LastPassword)"),
    ("PRIV-LOG-001", "AegisLogin"),
    ("STATIC-SECRET-AWS", "AKIA…N8RT"),
    ("STATIC-WIN-008", "DebuggableAttribute"),
    ("CMP-CRASH-001", "System.FormatException"),
    ("CMP-CRASH-001", "System.Text.Json.JsonException"),
    ("STAB-CRASH-001", "System.Text.Json.JsonException"),
]
NATIVE = [("STAB-CRASH-002", "0xC00000FD"), ("STAB-CRASH-002", "0xC0000409")]


@pytest.fixture
def script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("win_matrix", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _run(path: Path, findings: list[tuple[str, str]]) -> None:
    path.mkdir(parents=True)
    data: dict[str, Any] = {"findings": [{"rule_id": r, "title": t, "description": ""} for r, t in findings]}
    (path / "report.json").write_text(json.dumps(data), encoding="utf-8")


def _seed(root: Path, machine: str, seed: int, win: list[tuple[str, str]] = WIN) -> Path:
    base = root / machine / f"seed-{seed}"
    _run(base / "win", win)
    _run(base / "native", NATIVE)
    _run(base / "insecure", [("STATIC-WIN-004" if machine == "windows-11-arm" else "STATIC-WIN-001", "CFG")])
    return base


def test_all_seeded_bugs_are_matched(script: ModuleType, tmp_path: Path) -> None:
    for machine in script.MACHINES:
        result = script.seed_result(_seed(tmp_path, machine, 41), machine)
        assert result["ratio"] == 1.0, (machine, result["found"])
        assert result["negatives"] == []
        assert result["missing"] == []


def test_acceptance_needs_two_seeds_on_every_machine(script: ModuleType, tmp_path: Path) -> None:
    for machine in script.MACHINES:
        _seed(tmp_path, machine, 41)
        _seed(tmp_path, machine, 42, WIN[4:])  # 11/15: eşiğin altında
    assert script.main([str(tmp_path)]) == 1
    for machine in script.MACHINES[:2]:
        _seed(tmp_path, machine, 43)
    assert script.main([str(tmp_path)]) == 1  # üçüncü makinede tek tohum geçti
    _seed(tmp_path, script.MACHINES[2], 43)
    assert script.main([str(tmp_path)]) == 0


def test_negative_finding_and_missing_run_reject(script: ModuleType, tmp_path: Path) -> None:
    seed = _seed(tmp_path / "a", "windows-2025", 41, [*WIN, ("PRIV-STORE-001", "Parola: secure.bin")])
    assert script.seed_result(seed, "windows-2025")["negatives"] == ["PRIV-STORE-001 (secure.bin)"]
    other = tmp_path / "b" / "seed-41"
    _run(other / "win", WIN)
    result = script.seed_result(other, "windows-2025")
    assert result["missing"] == ["native", "insecure"]
    assert not result["found"]["WN01a"]
    assert not result["found"]["WN02"]
