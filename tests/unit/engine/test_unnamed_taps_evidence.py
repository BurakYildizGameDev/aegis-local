"""Adsız düğme bulgusunun ekran görüntüsü kanıtlarını sınar."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from aegis.core.config import default_config_dir
from aegis.core.severity import SeverityRules, load_severity_rules
from aegis.engine.orchestrator import MAX_UNNAMED_SHOTS
from aegis.oracles.unnamed_taps import UnnamedTapsOracle

from .helpers import config, run_fake


def _many_windows(count: int) -> dict[str, Any]:
    screens: dict[str, Any] = {}
    for index in range(count):
        elements: list[dict[str, Any]] = [
            {"id": f"tap_{index}", "type": "button"},
        ]
        if index + 1 < count:
            elements.append(
                {"id": f"next_{index}", "type": "button", "text": "İleri", "goto": f"screen_{index + 1}"}
            )
        screens[f"screen_{index}"] = {"window": f".Window{index}", "elements": elements}
    return {"app_id": "p", "start": "screen_0", "screens": screens}


def _severity() -> SeverityRules:
    return load_severity_rules(default_config_dir() / "severity_rules.yaml")


def test_unnamed_finding_attaches_screenshot_evidence(tmp_path: Path) -> None:
    evidence_root = tmp_path / "run"
    result, events, _ = run_fake(
        tmp_path,
        _many_windows(2),
        evidence_root=evidence_root,
        oracles=[UnnamedTapsOracle()],
        severity=_severity(),
    )

    [finding] = [item for item in result.findings if item.rule_id == "UX-A11Y-001"]
    evidence = [
        event.data["ref"]
        for event in events
        if event.kind == "evidence" and event.data.get("finding_id") == finding.finding_id
    ]
    screenshots = [ref for ref in evidence if ref["kind"] == "screenshot"]
    assert screenshots
    assert all((evidence_root / ref["path"]).is_file() for ref in screenshots)


def test_unnamed_screenshot_evidence_is_capped(tmp_path: Path) -> None:
    result, events, _ = run_fake(
        tmp_path,
        _many_windows(MAX_UNNAMED_SHOTS + 2),
        cfg=config(duration_s=120),
        evidence_root=tmp_path / "run",
        oracles=[UnnamedTapsOracle()],
        severity=_severity(),
    )

    [finding] = [item for item in result.findings if item.rule_id == "UX-A11Y-001"]
    [summary] = [
        event for event in events if event.kind == "technical" and event.data.get("name") == "unnamed_taps"
    ]
    assert summary.data["evidence"]
    assert len(summary.data["evidence"]) <= MAX_UNNAMED_SHOTS
    assert any(
        event.kind == "evidence" and event.data.get("finding_id") == finding.finding_id for event in events
    )


def test_unnamed_finding_without_collector_has_no_evidence(tmp_path: Path) -> None:
    result, events, _ = run_fake(
        tmp_path,
        _many_windows(2),
        oracles=[UnnamedTapsOracle()],
        severity=_severity(),
    )

    assert any(item.rule_id == "UX-A11Y-001" for item in result.findings)
    [summary] = [
        event for event in events if event.kind == "technical" and event.data.get("name") == "unnamed_taps"
    ]
    assert summary.data["evidence"] == []
