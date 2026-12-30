"""Cihazın kendisi donduysa ve araç çok az eylem yapabildiyse rapor bunu söyler (ADR 0063)."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from aegis.core.clock import FakeClock
from aegis.core.events import EventWriter
from aegis.core.findings import Confidence, Finding, FindingCategory, Severity
from aegis.core.report import Report
from aegis.core.rundir import create_run_dir
from aegis.reporting.builder import DEVICE_HANG_NOTE, build_report


def _dialog(message: str) -> tuple[str, dict[str, Any]]:
    meta = {"dialog": "app_anr", "other_app": True, "message": message}
    return "device_event", {"event": {"type": "system_dialog", "metadata": meta}}


ANR: tuple[str, dict[str, Any]] = ("device_event", {"event": {"type": "anr"}})
SYSTEM = _dialog("Process system isn't responding Close app Wait")


def _report(tmp_path: Path, *steps: tuple[float, tuple[str, dict[str, Any]]], actions: int = 200) -> Report:
    run_dir = create_run_dir(tmp_path, "x", datetime(2026, 12, 26))
    clock = FakeClock()
    finding = Finding(
        finding_id="F-0001",
        fingerprint="a" * 16,
        rule_id="STAB-ANR-001",
        title="donma",
        category=FindingCategory.STABILITY,
        severity=Severity.MEDIUM,
        confidence=Confidence.CONFIRMED,
        description="Input dispatching timed out",
        first_seen_seq=1,
    )
    with EventWriter(run_dir.events_path, clock) as writer:
        writer.write("run_started", {"master_seed": 1, "platform": "android", "mode": "standard"})
        writer.write("finding", {"new": True, "finding": finding.model_dump(mode="json")})
        for _ in range(actions):
            writer.write("action_performed", {})
        for wait, (kind, data) in steps:
            clock.advance(wait)
            writer.write(kind, data)
        clock.advance(600)
        writer.write("run_finished", {"reason": "budget_exhausted"})
    return build_report(run_dir)


GONE = ("recovery", {"error": "DriverError: Error: rc 20 cmd: Can't find service: activity"})


@pytest.mark.parametrize("hang", [SYSTEM, _dialog("System UI isn't responding"), GONE])
def test_freeze_near_a_device_hang_is_only_possible(tmp_path: Path, hang: Any) -> None:
    report = _report(tmp_path, (10, ANR), (200, hang))
    [finding] = report.findings
    assert finding.confidence is Confidence.POSSIBLE
    assert finding.description.endswith(DEVICE_HANG_NOTE)
    assert any("Android'in kendisi yanıt vermedi" in note for note in report.limitations)


@pytest.mark.parametrize(
    "steps",
    [
        ((10, ANR),),
        ((10, ANR), (5, _dialog("Pixel Launcher isn't responding"))),
        ((10, ANR), (400, SYSTEM)),
        ((10, ANR), (400, ANR), (5, SYSTEM)),  # ilk donma cihazınkinden uzak
    ],
)
def test_other_freezes_stay_confirmed(tmp_path: Path, steps: Any) -> None:
    [finding] = _report(tmp_path, *steps).findings
    assert finding.confidence is Confidence.CONFIRMED


@pytest.mark.parametrize(("actions", "warned"), [(11, True), (65, True), (150, False), (0, False)])
def test_few_actions_are_reported(tmp_path: Path, actions: int, warned: bool) -> None:
    report = _report(tmp_path, actions=actions)
    assert any("eylem yapabildi" in note for note in report.limitations) is warned


def _screen(name: str, *, target: bool = True) -> tuple[float, tuple[str, dict[str, Any]]]:
    data = {"screen_hash": name, "window_name": ".Main", "is_target_app": target, "tree_available": True}
    return 1.0, ("screen_observed", data)


@pytest.mark.parametrize(
    ("steps", "actions", "warned"),
    [
        ((_screen("a"), _screen("a"), _screen("launcher", target=False)), 200, True),
        ((_screen("a"), _screen("b")), 200, False),
        ((_screen("a"),), 99, False),
        ((), 200, False),
    ],
)
def test_a_single_screen_is_reported(tmp_path: Path, steps: Any, actions: int, warned: bool) -> None:
    report = _report(tmp_path, *steps, actions=actions)
    assert any("tek ekranı görüldü" in note for note in report.limitations) is warned
