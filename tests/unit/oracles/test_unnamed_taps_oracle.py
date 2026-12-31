"""Adsız dokunma oracle'ı ve orkestratör geçişi."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from aegis.cli.commands.run import default_oracles
from aegis.core.config import default_config_dir
from aegis.core.findings import Confidence, Severity
from aegis.core.severity import load_severity_rules
from aegis.oracles.unnamed_taps import UnnamedTapsOracle

from ..engine.helpers import run_fake
from .test_a6_oracles import RecentCtx, ev


def item(
    resource_id: str | None = "p:id/action",
    class_name: str = "android.widget.Button",
    index: int = 0,
    count: int = 1,
) -> dict[str, Any]:
    """Sınama için tek bir adsız öğe sözlüğü üretir."""
    return {
        "window_name": ".Home",
        "resource_id": resource_id or "",
        "class_name": class_name,
        "bounds": {"x1": index * 30, "y1": 20, "x2": index * 30 + 24, "y2": 44},
        "count": count,
    }


def tap_screen(named: bool = False) -> dict[str, Any]:
    return {
        "app_id": "p",
        "start": "home",
        "screens": {
            "home": {
                "window": ".Home",
                "elements": [
                    {"id": "tap", "type": "button", "text": "Aç" if named else ""},
                    {"id": "again", "type": "button", "text": "Yenile", "goto": "home"},
                ],
            }
        },
    }


def test_technical_unnamed_taps_emits_one_stable_candidate() -> None:
    oracle = UnnamedTapsOracle()
    first = ev("technical", name="unnamed_taps", items=[item("p:id/first")])
    second = ev("technical", name="unnamed_taps", items=[item("p:id/other"), item(None)])
    [candidate] = oracle.on_event(RecentCtx([]), first)
    [other] = oracle.on_event(RecentCtx([]), second)
    assert candidate.rule_id == "UX-A11Y-001"
    assert candidate.confidence is Confidence.LIKELY
    assert candidate.fingerprint_key == other.fingerprint_key


def test_other_events_and_empty_items_are_ignored() -> None:
    oracle = UnnamedTapsOracle()
    assert oracle.on_event(RecentCtx([]), ev("technical", name="else", items=[item()])) == []
    assert oracle.on_event(RecentCtx([]), ev("screen_observed", name="unnamed_taps", items=[item()])) == []
    assert oracle.on_event(RecentCtx([]), ev("technical", name="unnamed_taps", items=[])) == []


def test_description_shows_window_identity_and_bounds() -> None:
    oracle = UnnamedTapsOracle()
    [resource] = oracle.on_event(RecentCtx([]), ev("technical", name="unnamed_taps", items=[item()]))
    [klass] = oracle.on_event(
        RecentCtx([]), ev("technical", name="unnamed_taps", items=[item(None, "android.widget.ImageButton")])
    )
    assert ".Home" in resource.description
    assert "action" in resource.description
    assert "x=0–24, y=20–44" in resource.description
    assert "ImageButton" in klass.description


def test_description_limits_items_but_extra_keeps_all_and_total() -> None:
    """Açıklama ilk 10 yeri yazar, fazlasını 'yer daha' der; başlık düğme sayısını gösterir."""
    rows = [item(f"p:id/tap_{n}", index=n) for n in range(12)]
    [candidate] = UnnamedTapsOracle().on_event(
        RecentCtx([]), ev("technical", name="unnamed_taps", total=12, items=rows)
    )
    assert "12 öğe" in candidate.title
    assert "2 yer daha" in candidate.description
    assert "tap_9" in candidate.description
    assert "tap_10" not in candidate.description
    assert candidate.extra["items"] == rows
    assert candidate.extra["buttons"] == 12
    [larger] = UnnamedTapsOracle().on_event(
        RecentCtx([]), ev("technical", name="unnamed_taps", total=15, items=rows)
    )
    assert "15 öğe" in larger.title
    assert larger.extra["buttons"] == 15


def test_grouped_item_count_is_shown_in_title_description_and_extra() -> None:
    """count=12 olan tek öğe başlık ve açıklamada belirtilir; count=1 iken küme sözü geçmez."""
    oracle = UnnamedTapsOracle()
    grouped_item = item(None, "android.widget.ImageButton", count=12)
    [grouped] = oracle.on_event(
        RecentCtx([]), ev("technical", name="unnamed_taps", total=1, items=[grouped_item])
    )
    assert "12 öğe" in grouped.title
    assert "aynı yerde 12 düğme" in grouped.description
    assert grouped.extra["buttons"] == 12
    assert grouped.extra["total"] == 1

    single_item = item("p:id/close", count=1)
    [single] = oracle.on_event(
        RecentCtx([]), ev("technical", name="unnamed_taps", total=1, items=[single_item])
    )
    assert "1 öğe" in single.title
    assert "aynı yerde" not in single.description
    assert single.extra["buttons"] == 1


def test_description_does_not_claim_legal_compliance() -> None:
    [candidate] = UnnamedTapsOracle().on_event(
        RecentCtx([]), ev("technical", name="unnamed_taps", items=[item()])
    )
    assert "mevzuatına uygunluğu göstermez" in candidate.description


def test_run_reports_one_low_finding_and_one_summary_event(tmp_path: Path) -> None:
    rules = load_severity_rules(default_config_dir() / "severity_rules.yaml")
    result, events, _ = run_fake(tmp_path, tap_screen(), oracles=[UnnamedTapsOracle()], severity=rules)
    findings = [f for f in result.findings if f.rule_id == "UX-A11Y-001"]
    assert len(findings) == 1
    assert findings[0].severity is Severity.LOW
    assert sum(e.kind == "technical" and e.data.get("name") == "unnamed_taps" for e in events) == 1


def test_named_tap_does_not_emit_event_or_finding(tmp_path: Path) -> None:
    rules = load_severity_rules(default_config_dir() / "severity_rules.yaml")
    result, events, _ = run_fake(
        tmp_path, tap_screen(named=True), oracles=[UnnamedTapsOracle()], severity=rules
    )
    assert not any(f.rule_id == "UX-A11Y-001" for f in result.findings)
    assert not any(e.kind == "technical" and e.data.get("name") == "unnamed_taps" for e in events)


def test_run_summary_finding_has_no_replay_action_chain(tmp_path: Path) -> None:
    rules = load_severity_rules(default_config_dir() / "severity_rules.yaml")
    result, _, _ = run_fake(tmp_path, tap_screen(), oracles=[UnnamedTapsOracle()], severity=rules)
    [finding] = [f for f in result.findings if f.rule_id == "UX-A11Y-001"]
    assert finding.related_action_ids == ()
    if finding.repro is not None:
        assert finding.repro.action_ids == ()


def test_default_run_oracles_include_unnamed_taps() -> None:
    assert any(isinstance(oracle, UnnamedTapsOracle) for oracle in default_oracles())
