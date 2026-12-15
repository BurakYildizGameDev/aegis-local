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
