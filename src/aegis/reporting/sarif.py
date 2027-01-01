"""SARIF 2.1.0 çıktısı (ilk sürüm) — TDD-1 §16.4.

Statik bulgular `static_location` kanıtındaki dosya + öğeyle konumlanır (APK içi yol; satır yok — APK'da
yalnızca bytecode var). Dinamik bulguların kaynak konumu yoktur: uygulama paketine bağlanır, kanıt
bağlantıları `properties` içindedir. GitHub code scanning gibi araçlar en az bir konum istediği için
her sonuçta bir `artifactLocation` vardır.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from aegis import __version__
from aegis.core.findings import EvidenceKind, Finding, Severity
from aegis.core.report import Report
from aegis.core.rundir import RunDir

SARIF_SCHEMA = "https://json.schemastore.org/sarif-2.1.0.json"
_LEVEL = {
    Severity.CRITICAL: "error",
    Severity.HIGH: "error",
    Severity.MEDIUM: "warning",
    Severity.LOW: "note",
    Severity.INFO: "note",
}
# GitHub code scanning `security-severity` (0–10): kritik ≥ 9, yüksek 7–8.9, orta 4–6.9, düşük < 4.
_SECURITY_SEVERITY = {
    Severity.CRITICAL: "9.5",
    Severity.HIGH: "8.0",
    Severity.MEDIUM: "5.5",
    Severity.LOW: "3.0",
    Severity.INFO: "1.0",
}


def build_sarif(report: Report, run_dir: RunDir, artifact: str | None = None) -> dict[str, Any]:
    rules: dict[str, dict[str, Any]] = {}
    results = []
    package = artifact or (report.run.app.app_id if report.run.app else "app")
    for finding in report.findings:
        if finding.rule_id not in rules:
            rules[finding.rule_id] = _rule(finding)
        results.append(_result(finding, list(rules).index(finding.rule_id), run_dir, package))
    return {
        "$schema": SARIF_SCHEMA,
        "version": "2.1.0",
        "runs": [
            {
                "tool": {
                    "driver": {
                        "name": "AegisLocal",
                        "version": __version__,
                        "semanticVersion": __version__.split("+")[0],
                        "rules": list(rules.values()),
                    }
                },
                "automationDetails": {"id": f"aegis/{report.run.run_id}"},
                "columnKind": "unicodeCodePoints",
                "results": results,
                "properties": {
                    "mode": report.run.mode,
                    "app": report.run.app.app_id if report.run.app else None,
                    "limitations": list(report.limitations),
                    # Sonuçlarda yer almazlar: kod tarama araçlarının çoğu `suppressions` alanını yok sayıp
                    # uyarı açar.
                    "suppressed": [
                        {
                            "ruleId": s.finding.rule_id,
                            "fingerprint": s.finding.fingerprint,
                            "reason": s.reason,
                        }
                        for s in report.suppressed
                    ],
                },
            }
        ],
    }


def write_sarif_report(report: Report, run_dir: RunDir, artifact: str | None = None) -> Path:
    path = run_dir.report_sarif_path
    tmp = path.with_suffix(".sarif.tmp")
    data = build_sarif(report, run_dir, artifact)
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    os.replace(tmp, path)
    return path


def _rule(finding: Finding) -> dict[str, Any]:
    tags = [finding.category.value]
    if finding.cwe:
        tags.append(f"external/cwe/{finding.cwe.lower()}")
    if finding.masvs:
        tags.append(finding.masvs)
    if finding.maswe:
        tags.append(finding.maswe)
    tags.append("security" if finding.category.value != "stability" else "reliability")
    return {
        "id": finding.rule_id,
        "name": finding.rule_id,
        "shortDescription": {"text": finding.title},
        "defaultConfiguration": {"level": _LEVEL[finding.severity]},
        "properties": {
            "security-severity": _SECURITY_SEVERITY[finding.severity],
            "precision": {"confirmed": "very-high", "likely": "high", "possible": "medium"}[
                finding.confidence.value
            ],
            "tags": tags,
        },
    }


def _result(finding: Finding, index: int, run_dir: RunDir, package: str) -> dict[str, Any]:
    location = _static_location(finding, run_dir)
    if location is not None:
        physical = {"artifactLocation": {"uri": location.get("file") or package}}
        logical = location.get("element") or ""
    else:
        physical = {"artifactLocation": {"uri": package}}
        logical = ""
    loc: dict[str, Any] = {"physicalLocation": physical}
    if logical:
        loc["logicalLocations"] = [{"fullyQualifiedName": logical}]
    result: dict[str, Any] = {
        "ruleId": finding.rule_id,
        "ruleIndex": index,
        "level": _LEVEL[finding.severity],
        "message": {"text": f"{finding.title}. {finding.description}"},
        "locations": [loc],
        "partialFingerprints": {"aegisFingerprint/v1": finding.fingerprint},
        "properties": {
            "finding_id": finding.finding_id,
            "severity": finding.severity.value,
            "confidence": finding.confidence.value,
            "occurrences": finding.occurrences,
            "origins": list(finding.origins),
            "evidence": [ref.path for ref in finding.evidence],
        },
    }
    if finding.remediation:
        result["properties"]["remediation"] = finding.remediation
    return result


def _static_location(finding: Finding, run_dir: RunDir) -> dict[str, Any] | None:
    for ref in finding.evidence:
        if ref.kind is not EvidenceKind.STATIC_LOCATION:
            continue
        try:
            data = json.loads((run_dir.root / ref.path).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"file": ref.caption.split(" ", 1)[0], "element": ref.caption.partition(" ")[2]}
        return data if isinstance(data, dict) else None
    return None
