"""A11 STATIC fazı: orkestratörde (fake sürücü + sentetik statik sonuç) ve yalnızca statik koşuda
(`run_static_only`) olay akışı, bulgu (repro yok), konum kanıtı, rapor bölümü, sınırlamalar ve SARIF."""

from __future__ import annotations

import json
from pathlib import Path

from aegis.core.clock import FakeClock
from aegis.core.config import RunConfig
from aegis.core.events import EventReader, EventWriter
from aegis.core.findings import Confidence, EvidenceKind, Severity
from aegis.core.hints import ComponentHint, DynamicHints, StaticLocation, StaticResult
from aegis.core.models import AppInfo
from aegis.core.rundir import RunDir
from aegis.core.severity import SeverityRules
from aegis.engine.static_phase import run_static_only
from aegis.reporting.builder import LIMITATION_STATIC_ONLY, build_report
from aegis.reporting.html_report import render_html
from aegis.reporting.sarif import build_sarif
from aegis.static.base import finding

from .helpers import run_fake
from .test_orchestrator import CALM

RULES = SeverityRules(
    {"STATIC-AND-*": Severity.LOW, "STATIC-AND-007": Severity.HIGH, "STAB-CRASH-*": Severity.HIGH}
)


def static_result(complete: bool = True) -> StaticResult:
    return StaticResult(
        app=AppInfo(app_id="com.x", version_name="1.0", declared_screens=("com.x.Main",)),
        findings=(
            finding(
                "STATIC-AND-007",
                "Provider açık",
                "açıklama",
                StaticLocation(file="AndroidManifest.xml", element="provider com.x.P", excerpt="<provider>"),
            ),
            finding(
                "STATIC-AND-007",  # aynı konum: tekilleştirilir
                "Provider açık",
                "açıklama",
                StaticLocation(file="AndroidManifest.xml", element="provider com.x.P"),
            ),
            finding(
                "STATIC-AND-CODE-007",
                "MD5",
                "zayıf özet",
                StaticLocation(file="classes2.dex", element="Lcom/x/H;->h()V"),
                confidence=Confidence.POSSIBLE,
            ),
        ),
        hints=DynamicHints(
            exported_components=(
                ComponentHint(kind="provider", name="com.x.P", exported=True, permission_protected=False),
            ),
            deep_link_patterns=("x://open/*",),
            candidate_hosts=("api.x.test",),
        ),
        depth="full",
        complete=complete,
        limitations=() if complete else ("Kod analizi zaman sınırını aştı.",),
        stats={"dex": 2, "total_s": 1.5},
    )


def test_static_phase_in_orchestrator(tmp_path: Path) -> None:
    def runner() -> StaticResult:
        return static_result(complete=False)

    result, events, orch = run_fake(
        tmp_path,
        CALM,
        evidence_root=tmp_path,
        severity=RULES,
        on_orchestrator=lambda o: setattr(o, "static", runner),
    )
    phases = [e.data["to"] for e in events if e.kind == "phase_changed"]
    assert phases[:3] == ["preflight", "static", "setup"]
    static_events = [e for e in events if e.kind == "static_finding"]
    assert len(static_events) == 3
    new = [e.data["finding"] for e in events if e.kind == "finding" and e.data["new"]]
    statics = [f for f in new if f["rule_id"].startswith("STATIC")]
    assert len(statics) == 2
    assert all(f["repro"] is None for f in statics)
    assert orch.hints is not None
    assert orch.hints.deep_link_patterns == ("x://open/*",)
    assert result.static is not None
    assert "total_s" not in json.dumps([e.data for e in events])  # süre olaylara yazılmaz

    report = build_report(RunDir(tmp_path))
    assert report.static["depth"] == "full"
    assert report.static["complete"] is False
    assert "Statik analiz: Kod analizi zaman sınırını aştı." in report.limitations
    provider = next(f for f in report.findings if f.rule_id == "STATIC-AND-007")
    assert [e.kind for e in provider.evidence] == [EvidenceKind.STATIC_LOCATION]
    html = render_html(report, RunDir(tmp_path))
    assert "Statik analiz" in html
    assert "x://open/*" in html
    assert "Konum (yapı dosyası)" in html


def test_static_failure_does_not_stop_run(tmp_path: Path) -> None:
    def broken() -> StaticResult:
        raise RuntimeError("bozuk APK")

    result, events, _ = run_fake(tmp_path, CALM, on_orchestrator=lambda o: setattr(o, "static", broken))
    assert result.reason == "budget_exhausted"
    assert any(e.kind == "technical" and e.data.get("name") == "static_failed" for e in events)
    report = build_report(RunDir(tmp_path))
    assert any("Statik analiz başarısız" in note for note in report.limitations)


def test_static_only_run_report_and_sarif(tmp_path: Path) -> None:
    clock = FakeClock()
    with EventWriter(tmp_path / "events.jsonl", clock) as writer:
        result, new = run_static_only(static_result, writer, RunConfig(), RULES, clock, tmp_path)
    assert len(new) == 2
    events = list(EventReader(tmp_path / "events.jsonl"))
    assert [e.kind for e in events][-1] == "run_finished"
    assert events[-1].data["reason"] == "static_complete"
    assert RunDir(tmp_path).is_finished()

    report = build_report(RunDir(tmp_path))
    assert report.run.mode == "static"
    assert report.run.app is not None
    assert report.run.app.app_id == "com.x"
    assert report.run.device is None
    assert LIMITATION_STATIC_ONLY in report.limitations
    assert not any("Ağ yakalama" in note for note in report.limitations)
    assert not any("erken bitti" in note for note in report.limitations)

    sarif = build_sarif(report, RunDir(tmp_path), "app.apk")
    run = sarif["runs"][0]
    assert sarif["version"] == "2.1.0"
    assert [r["id"] for r in run["tool"]["driver"]["rules"]] == ["STATIC-AND-007", "STATIC-AND-CODE-007"]
    by_rule = {r["ruleId"]: r for r in run["results"]}
    provider = by_rule["STATIC-AND-007"]
    assert provider["level"] == "error"
    assert provider["locations"][0]["physicalLocation"]["artifactLocation"]["uri"] == "AndroidManifest.xml"
    assert provider["locations"][0]["logicalLocations"][0]["fullyQualifiedName"] == "provider com.x.P"
    assert by_rule["STATIC-AND-CODE-007"]["locations"][0]["physicalLocation"]["artifactLocation"]["uri"] == (
        "classes2.dex"
    )
    assert provider["partialFingerprints"]["aegisFingerprint/v1"]
    assert result.app.app_id == "com.x"


def test_sarif_dynamic_findings_point_to_package(tmp_path: Path) -> None:
    from .test_orchestrator import ALWAYS_CRASH

    run_fake(tmp_path, ALWAYS_CRASH, evidence_root=tmp_path)
    report = build_report(RunDir(tmp_path))
    sarif = build_sarif(report, RunDir(tmp_path), "notes.apk")
    result = sarif["runs"][0]["results"][0]
    assert result["ruleId"].startswith("STAB-CRASH")
    assert result["locations"][0]["physicalLocation"]["artifactLocation"]["uri"] == "notes.apk"
    assert "logicalLocations" not in result["locations"][0]
