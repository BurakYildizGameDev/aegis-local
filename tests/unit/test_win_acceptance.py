from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
_SPEC = importlib.util.spec_from_file_location("win_acceptance", REPO / "scripts" / "win_acceptance.py")
assert _SPEC is not None
assert _SPEC.loader is not None
_MODULE = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = _MODULE
_SPEC.loader.exec_module(_MODULE)
coverage = _MODULE.coverage
found_rules = _MODULE.found_rules
disabled_oracles = _MODULE.disabled_oracles


def test_coverage_counts_target_windows(tmp_path: Path) -> None:
    events = tmp_path / "events.jsonl"
    rows = [
        {"kind": "screen_observed", "data": {"is_target_app": True, "window_name": name}}
        for name in ("loginForm", "mainForm", "editorForm", "alien")
    ]
    events.write_text("\n".join(json.dumps(row) for row in rows), encoding="utf-8")
    ratio, seen = coverage(tmp_path)
    assert ratio == 0.5
    assert seen == {"loginForm", "mainForm", "editorForm", "alien"}  # tanı için bütün hedef pencereler


def test_found_rules_and_disabled_oracles(tmp_path: Path) -> None:
    rows = [
        {"kind": "technical", "data": {"name": "oracles_disabled", "oracles": ["HandleTrendOracle"]}},
        {"kind": "finding", "data": {"new": True, "finding": {"rule_id": "PRIV-STORE-001"}}},
        {"kind": "finding", "data": {"new": False, "finding": {"rule_id": "PRIV-LOG-001"}}},
    ]
    (tmp_path / "events.jsonl").write_text(
        "\n".join(json.dumps(row) for row in rows) + "\nbozuk", encoding="utf-8"
    )
    assert found_rules(tmp_path) == {"PRIV-STORE-001"}  # yalnızca yeni bulgular
    assert disabled_oracles(tmp_path) == ["HandleTrendOracle"]
    (tmp_path / "events.jsonl").write_text("", encoding="utf-8")
    assert disabled_oracles(tmp_path) == []
