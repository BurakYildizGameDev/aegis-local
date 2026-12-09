"""`report.json` ve `findings.json` yazımı (minimal, A2). HTML/SARIF/JUnit A9'da."""

from __future__ import annotations

import json
import os
from pathlib import Path

from aegis.core.report import Report
from aegis.core.rundir import RunDir


def write_json_report(report: Report, run_dir: RunDir) -> Path:
    _atomic_write(run_dir.report_json_path, report.model_dump_json(indent=2) + "\n")
    findings = [f.model_dump(mode="json") for f in report.findings]
    _atomic_write(run_dir.findings_path, json.dumps(findings, indent=2, ensure_ascii=False) + "\n")
    return run_dir.report_json_path


def _atomic_write(path: Path, text: str) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    os.replace(tmp, path)
