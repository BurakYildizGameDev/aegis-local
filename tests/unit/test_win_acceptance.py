from __future__ import annotations

import json
from pathlib import Path

from scripts.win_acceptance import coverage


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
