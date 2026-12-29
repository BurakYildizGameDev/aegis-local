"""A9: kanıt bağlama (orkestratör), HTML rapor — çevrimdışı, XSS metin olarak, kanıt galerisi —
`aegis report` komutu ve otomatik sınırlamalar."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from aegis.cli.app import app
from aegis.core.rundir import RunDir
from aegis.oracles.canary_leak import CanaryLeakOracle
from aegis.oracles.crash import CrashOracle
from aegis.reporting.builder import LIMITATION_NO_STORAGE, build_report
from aegis.reporting.html_report import _code_spans, render_html

from ..engine.helpers import config, run_fake

XSS = '<script>alert("x")</script>'
IMG = "<img src=x onerror=alert(1)>"


def model() -> dict[str, Any]:
    return {
        "app_id": "com.aegis.fake.xss",
        "start": "home",
        "screens": {
            "home": {
                "window": ".MainActivity",
                "elements": [
                    {"id": "title", "type": "text", "text": IMG},
                    {"id": "boom", "type": "button", "text": "Kaydet"},
                ],
            }
        },
        "bugs": [
            {
                "id": "X",
                "when": {"screen": "home", "tap": "boom"},
                "then": "crash_managed",
                "exception": "java.lang.IllegalStateException",
                "message": XSS,
            }
        ],
    }


def _run(tmp_path: Path, seed: int = 2, name: str = "events.jsonl") -> tuple[Any, list[Any], RunDir]:
    result, events, orch = run_fake(
        tmp_path,
        model(),
        seed=seed,
        cfg=config(duration_s=20),
        oracles=[CrashOracle(), CanaryLeakOracle()],
        evidence_root=tmp_path,
        name=name,
    )
    (tmp_path / "screen_graph.json").write_text(json.dumps(orch.graph.to_json()), encoding="utf-8")
    return result, events, RunDir(tmp_path)


def test_findings_get_evidence_events_and_files(tmp_path: Path) -> None:
    result, events, run_dir = _run(tmp_path)
    assert result.findings
    attached = [e.data for e in events if e.kind == "evidence"]
    kinds = {a["ref"]["kind"] for a in attached}
    assert {"stacktrace", "screenshot", "log_excerpt"} <= kinds
    for item in attached:
        assert (tmp_path / item["ref"]["path"]).is_file()
    report = build_report(run_dir)
    crash = next(f for f in report.findings if f.rule_id == "STAB-CRASH-001")
    assert {e.kind.value for e in crash.evidence} >= {"stacktrace", "screenshot", "log_excerpt"}
    log = next(e for e in crash.evidence if e.kind.value == "log_excerpt")
    assert "AndroidRuntime" in (tmp_path / log.path).read_text(encoding="utf-8")
    finished = next(e for e in events if e.kind == "run_finished").data["evidence"]
    assert finished["attached"] == len(attached)
    assert not finished["quota_exceeded"]


def test_same_seed_same_events_with_evidence(tmp_path: Path) -> None:
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir()
    b.mkdir()
    _run(a)
    _run(b)
    assert (a / "events.jsonl").read_bytes() == (b / "events.jsonl").read_bytes()


def test_html_is_offline_single_file_and_escapes_untrusted_text(tmp_path: Path) -> None:
    _, _, run_dir = _run(tmp_path)
    html = render_html(build_report(run_dir), run_dir)
    assert XSS not in html
    assert IMG not in html
    assert "&lt;script&gt;alert(&#34;x&#34;)&lt;/script&gt;" in html  # metin olarak görünür
    assert html.count("<script>") == 1  # yalnızca raporun kendi satır içi betiği
    assert "default-src 'none'" in html
    external = re.findall(r"""(?:src|href|action)\s*=\s*["']?\s*(?:https?:)?//""", html, re.IGNORECASE)
    assert external == []
    assert "@import" not in html
    assert "url(" not in html
    assert "data:image/" in html  # ekran görüntüsü önizlemesi gömülü
    assert "Stack trace" in html or "Ham kayıt" in html
    assert "Keşif haritası" in html
    assert "<svg" in html


def test_backticks_become_code_and_untrusted_html_stays_text() -> None:
    assert _code_spans(f"`a<b>` ve {XSS}") == (
        "<code>a&lt;b&gt;</code> ve &lt;script&gt;alert(&#34;x&#34;)&lt;/script&gt;"
    )
    assert _code_spans(f"`{IMG}`") == "<code>&lt;img src=x onerror=alert(1)&gt;</code>"
    assert _code_spans("tek ` işaret") == "tek ` işaret"


def test_report_command_regenerates_and_rejects_bad_format(tmp_path: Path) -> None:
    _, _, run_dir = _run(tmp_path)
    runner = CliRunner()
    ok = runner.invoke(app, ["report", str(tmp_path)])
    assert ok.exit_code == 0, ok.output
    assert run_dir.report_html_path.is_file()
    assert run_dir.report_json_path.is_file()
    only_json = runner.invoke(app, ["report", str(tmp_path), "--format", "json"])
    assert only_json.exit_code == 0
    bad = runner.invoke(app, ["report", str(tmp_path), "--format", "pdf"])
    assert bad.exit_code == 3
    missing = runner.invoke(app, ["report", str(tmp_path / "yok")])
    assert missing.exit_code == 3


def test_automatic_limitations(tmp_path: Path) -> None:
    _, _, run_dir = _run(tmp_path)
    lines = run_dir.events_path.read_text(encoding="utf-8").splitlines()
    patched = []
    for line in lines:
        event = json.loads(line)
        if event["kind"] == "run_started":
            event["data"]["platform"] = "android"
            event["data"]["capabilities"] = ["tap"]
        if event["kind"] == "screen_observed":
            event["data"]["tree_available"] = False
        if event["kind"] == "telemetry":
            event["data"]["snapshot"]["metrics"] = {"activities": 2.0}  # GC zorlanmamış
        if event["kind"] == "run_finished":
            event["data"]["evidence"] = {"quota_exceeded": True, "max_bytes": 500 * 1024 * 1024, "removed": 7}
        patched.append(json.dumps(event, ensure_ascii=False))
    run_dir.events_path.write_text("\n".join(patched) + "\n", encoding="utf-8")
    limits = build_report(run_dir).limitations
    assert LIMITATION_NO_STORAGE in limits
    assert any("UI ağacı okunamadı" in item for item in limits)
    assert any("PERF-MEM-002" in item for item in limits)
    assert any("Kanıt kotası (500 MB) aşıldı" in item and "7 kanıt" in item for item in limits)


def _windows_events(run_dir: RunDir, frameworks: list[str], named: int) -> None:
    """Sahte koşuyu Windows koşusu gibi gösterir: hedef ekranlar yalnız iki eklenen ekrandır (biri kör)."""
    patched = []
    for line in run_dir.events_path.read_text(encoding="utf-8").splitlines():
        event = json.loads(line)
        data = event["data"]
        if event["kind"] == "run_started":
            data["platform"] = "windows"
        if event["kind"] == "screen_observed":
            data["is_target_app"] = False
        if event["kind"] == "run_finished":
            for screen_hash, blind in (("img:kor", True), ("s:form", False)):
                observed = {
                    "screen_hash": screen_hash,
                    "is_target_app": True,
                    "tree_available": not blind,
                    "actionable_count": 0 if blind else 4,
                    "named_actionable_count": 0 if blind else named,
                }
                patched.append(json.dumps({**event, "kind": "screen_observed", "data": observed}))
            static = {"name": "static_summary", "hints": {"ui_frameworks": frameworks}}
            patched.append(json.dumps({**event, "kind": "technical", "data": static}))
        patched.append(json.dumps(event, ensure_ascii=False))
    run_dir.events_path.write_text("\n".join(patched) + "\n", encoding="utf-8")


def test_windows_ui_tree_quality_and_notes(tmp_path: Path) -> None:
    """(W9, ADR 0047 §4) ui_tree özeti; Swing + kör ekran notu; adlı öğe oranı düşükse not."""
    _, _, run_dir = _run(tmp_path)
    _windows_events(run_dir, ["swing"], named=1)
    report = build_report(run_dir)
    tree = report.coverage["ui_tree"]
    assert tree["blind_screens"] == 1
    assert tree["target_screens"] == 2
    assert tree["median_actionable"] == 2
    assert tree["named_ratio"] == 0.25
    assert any("Java Swing" in item for item in report.limitations)
    assert any("%25'inin adı var" in item for item in report.limitations)
    html = render_html(report, run_dir)
    assert "2 hedef ekran · 1 kör ekran · ekran başına medyan 2 öğe · adlı öğe %25" in html


@pytest.mark.parametrize(("applied", "noted"), [(True, False), (False, True)])
def test_swing_note_depends_on_the_java_access_bridge(tmp_path: Path, applied: bool, noted: bool) -> None:
    """(W9b, ADR 0048 §8) Köprü açıldıysa "Swing okunamıyor" denmez; açılmadıysa nedeni yazılır."""
    _, _, run_dir = _run(tmp_path)
    _windows_events(run_dir, ["swing"], named=1)
    lines = run_dir.events_path.read_text(encoding="utf-8").splitlines()
    data = {"name": "java_access_bridge", "applied": applied, "reason": "no_jdk_accessibility"}
    bridge = json.dumps({**json.loads(lines[0]), "kind": "technical", "data": data})
    run_dir.events_path.write_text("\n".join([lines[0], bridge, *lines[1:]]) + "\n", encoding="utf-8")
    swing = [item for item in build_report(run_dir).limitations if "Java Swing" in item]
    assert bool(swing) is noted
    assert all("no_jdk_accessibility" in item for item in swing)


def test_windows_notes_absent_when_tree_is_good(tmp_path: Path) -> None:
    _, _, run_dir = _run(tmp_path)
    _windows_events(run_dir, ["winforms"], named=4)
    limits = build_report(run_dir).limitations
    assert not any("Java Swing" in item or "adı var" in item for item in limits)


def test_collector_ui_tree_is_redacted_and_log_window_waits(tmp_path: Path) -> None:
    from aegis.core.clock import FakeClock
    from aegis.core.config import EvidenceSection
    from aegis.core.events import RunEvent
    from aegis.core.findings import Confidence, Finding, FindingCategory, Severity
    from aegis.core.models import AppLogLine, Capability
    from aegis.core.redaction import Redactor
    from aegis.drivers.fake.app_model import FakeAppModel
    from aegis.drivers.fake.driver import FakeDriver
    from aegis.engine.evidence_collector import EvidenceCollector

    clock = FakeClock()
    driver = FakeDriver(FakeAppModel.model_validate(model()), clock)
    emitted: list[dict[str, Any]] = []
    redactor = Redactor((), ["Gizli-Parola-1"])
    collector = EvidenceCollector(
        EvidenceSection(),
        tmp_path,
        driver,
        frozenset({Capability.SCREENSHOT}),
        clock,
        lambda kind, data: emitted.append(data) or 0,
        redactor.redact_obj,
    )
    collector.on_log_lines([AppLogLine(timestamp=0.5, text="D/Login(1): parola Gizli-Parola-1")])
    screen = driver.get_screen().model_copy(update={"window_name": "Gizli-Parola-1 ekranı"})
    finding = Finding(
        finding_id="F-0001",
        fingerprint="f",
        rule_id="X",
        title="t",
        category=FindingCategory.STABILITY,
        severity=Severity.LOW,
        confidence=Confidence.LIKELY,
        description="d",
        first_seen_seq=1,
    )
    event = RunEvent(seq=1, ts=1.0, kind="screen_observed", data={})
    clock.advance(1.0)
    collector.on_finding(finding, ("ui_tree_now", "log_window:-1s:+2s"), event, screen)
    assert [d["ref"]["kind"] for d in emitted] == ["ui_tree"]
    tree = (tmp_path / emitted[0]["ref"]["path"]).read_text(encoding="utf-8")
    assert "Gizli-Parola-1" not in tree
    collector.flush()
    assert len(emitted) == 1  # +2 sn henüz dolmadı
    collector.on_log_lines([AppLogLine(timestamp=2.5, text="D/X(1): sonra")])
    clock.advance(2.0)
    collector.flush()
    log = (tmp_path / emitted[-1]["ref"]["path"]).read_text(encoding="utf-8")
    assert emitted[-1]["ref"]["kind"] == "log_excerpt"
    assert "sonra" in log
    assert "Gizli-Parola-1" not in log
    assert "REDACTED" in log
