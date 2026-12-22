"""Uzun koşu kabulü: Windows'ta ağ kaydı aranmaz, bellek ve kota yine denetlenir."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

_SPEC = importlib.util.spec_from_file_location(
    "long_run", Path(__file__).resolve().parents[3] / "scripts" / "ci" / "long_run.py"
)
assert _SPEC is not None
assert _SPEC.loader is not None
long_run = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(long_run)


def _kosu(root: Path, platform: str, peak: int = 300, growth: float = 2.0) -> None:
    run = root / "kosu-1"
    (run / "evidence").mkdir(parents=True)
    (run / "events.jsonl").write_text("{}\n", encoding="utf-8")
    manifest = {
        "platform": platform,
        "config": {"network": {"raw_log_max_mb": 15}, "evidence": {"max_mb": 10}},
        "memory": {"peak_mb": peak, "late_growth_mb_per_h": growth},
        "timings": {},
        "over_budget": [],
    }
    report = {
        "run": {"reason": "budget_exhausted", "duration_s": 7201.0},
        "limitations": ["Kanıt kotası doldu"],
    }
    (run / "run.json").write_text(json.dumps(manifest), encoding="utf-8")
    (run / "report.json").write_text(json.dumps(report), encoding="utf-8")


@pytest.mark.parametrize(
    ("platform", "peak", "growth", "code"),
    [
        ("windows", 300, 2.0, 0),
        ("windows", 1100, 2.0, 1),
        ("windows", 300, 45.0, 1),
        ("android", 300, 2.0, 1),  # ham ağ kaydı yok
    ],
)
def test_long_run_acceptance(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, platform: str, peak: int, growth: float, code: int
) -> None:
    _kosu(tmp_path, platform, peak, growth)
    monkeypatch.setattr("sys.argv", ["long_run.py", str(tmp_path), "7200"])
    assert long_run.main() == code
