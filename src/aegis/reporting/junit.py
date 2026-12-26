"""`junit.xml` — CI sistemlerinin test sonucu biçimi (TDD-1 §16.4, ADR 0035).

- Eşik ve üstündeki her bulgu başarısız bir testtir; CI arayüzleri testin yalnızca ilk hatasını gösterdiği
  için bulgular tek testte toplanmaz.
- Eşik üstü bulgusu olmayan her alan (kategori) tek bir geçen testtir. **Denenmeyen alan geçmiş sayılmaz**:
  `skipped` olur (ör. ağ yakalama kapalıysa `network`).
- Bastırılan bulgular gerekçesiyle `skipped` olur. Yarıda kalan koşu bir `error`dur.
"""

from __future__ import annotations

import os
import re
import xml.etree.ElementTree as ET
from pathlib import Path

from aegis.core.findings import Finding, FindingCategory, Severity
from aegis.core.report import Report
from aegis.core.rundir import RunDir
from aegis.reporting.builder import NORMAL_REASONS, REPLAY_REASONS, SEVERITY_ORDER

# XML 1.0'da bulunamayan karakterler: uygulama metinleri ve payload'lar bunları taşıyabilir.
_ILLEGAL = re.compile("[^\t\n\r\u0020-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")
_AREAS = {
    FindingCategory.STABILITY: "kararlılık",
    FindingCategory.PERFORMANCE: "performans",
    FindingCategory.STATIC_SECURITY: "statik güvenlik",
    FindingCategory.DYNAMIC_SECURITY: "dinamik güvenlik",
    FindingCategory.PRIVACY: "gizlilik",
    FindingCategory.NETWORK: "ağ",
    FindingCategory.AUTHZ: "yetkilendirme",
}


def build_junit(report: Report, fail_on: Severity | None) -> str:
    """`fail_on` None ise hiçbir bulgu testi düşürmez."""
    limit = SEVERITY_ORDER.index(fail_on) if fail_on is not None else -1
    failing = [f for f in report.findings if SEVERITY_ORDER.index(f.severity) <= limit]
    suite = ET.Element(
        "testsuite", name=_clean(f"aegis {report.run.app.app_id if report.run.app else ''}").strip()
    )
    counts = {"tests": 0, "failures": 0, "errors": 0, "skipped": 0}

    def case(category: str, name: str) -> ET.Element:
        counts["tests"] += 1
        return ET.SubElement(suite, "testcase", classname=f"aegis.{category}", name=_clean(name), time="0")

    run = case("run", "koşu tamamlandı")
    run.set("time", f"{report.run.duration_s:.1f}")
    if report.run.reason not in NORMAL_REASONS | REPLAY_REASONS:
        counts["errors"] += 1
        _child(
            run,
            "error",
            f"koşu yarıda kaldı: {report.run.reason or 'bilinmiyor'}",
            "\n".join(report.limitations),
        )
    for category, title in _AREAS.items():
        hits = [f for f in failing if f.category is category]
        for finding in hits:
            counts["failures"] += 1
            element = case(category.value, f"{finding.rule_id}: {finding.title} [{finding.fingerprint}]")
            _child(element, "failure", f"{finding.severity.value}: {finding.title}", _details(finding))
        if not hits:
            element = case(category.value, title)
            if (reason := _untested(report, category)) is not None:
                counts["skipped"] += 1
                _child(element, "skipped", reason)
    for item in report.suppressed:
        counts["skipped"] += 1
        f = item.finding
        element = case(f.category.value, f"{f.rule_id}: {f.title} [{f.fingerprint}]")
        _child(element, "skipped", f"bastırıldı: {item.reason}")
    for key, value in counts.items():
        suite.set(key, str(value))
    suite.set("time", f"{report.run.duration_s:.1f}")
    if report.run.started_at:
        suite.set("timestamp", report.run.started_at)
    below = [f for f in report.findings if f not in failing]
    if below:
        lines = [f"[{f.severity.value}] {f.finding_id} {f.rule_id}: {f.title}" for f in below]
        ET.SubElement(suite, "system-out").text = _clean("Eşiğin altındaki bulgular:\n" + "\n".join(lines))
    root = ET.Element("testsuites")
    root.append(suite)
    ET.indent(root)
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode") + "\n"


def write_junit_report(report: Report, run_dir: RunDir, fail_on: Severity | None) -> Path:
    path = run_dir.junit_path
    tmp = path.with_suffix(".xml.tmp")
    tmp.write_text(build_junit(report, fail_on), encoding="utf-8", newline="\n")
    os.replace(tmp, path)
    return path


def _untested(report: Report, category: FindingCategory) -> str | None:
    """Alan bu koşuda denenmediyse nedeni."""
    if report.run.mode == "static" and category is not FindingCategory.STATIC_SECURITY:
        return "yalnızca statik analiz yapıldı"
    if report.run.mode == "authz" and category is not FindingCategory.AUTHZ:
        return "yalnızca yetkilendirme testi yapıldı"
    if report.run.reason in REPLAY_REASONS:
        return "yalnızca kaydedilmiş adımlar yeniden oynatıldı"
    if report.run.reason not in NORMAL_REASONS:
        return "koşu yarıda kaldı"
    if category is FindingCategory.STATIC_SECURITY and not report.static:
        return "statik analiz çalışmadı"
    if category is FindingCategory.DYNAMIC_SECURITY and not report.components.get("cases_run"):
        return "dışa açık bileşenler denenmedi"
    if category is FindingCategory.NETWORK and not report.network.get("flows"):
        return "ağ trafiği yakalanmadı"
    if category is FindingCategory.AUTHZ and not (report.network.get("authz") or {}).get("tested"):
        return "yetkilendirme testi çalışmadı"
    return None


def _details(finding: Finding) -> str:
    lines = [finding.description]
    if finding.repro is not None:
        lines.append(f"Tekrar: {finding.repro.replay_command}")
    lines += [f"Kanıt: {ref.path}" for ref in finding.evidence]
    if finding.remediation:
        lines.append(f"Öneri: {finding.remediation}")
    return "\n".join(lines)


def _child(parent: ET.Element, tag: str, message: str, text: str = "") -> None:
    element = ET.SubElement(parent, tag, message=_clean(message))
    if text:
        element.text = _clean(text)


def _clean(text: str) -> str:
    return _ILLEGAL.sub("\ufffd", text)
