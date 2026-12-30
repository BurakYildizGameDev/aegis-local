from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import pytest

from aegis.core.clock import FakeClock
from aegis.core.events import EventWriter
from aegis.core.findings import Severity
from aegis.core.fingerprint import FINGERPRINT_VERSION
from aegis.core.rundir import create_run_dir
from aegis.reporting.builder import (
    LIMITATION_FAKE,
    LIMITATION_NO_NETWORK,
    LIMITATION_NOT_LAUNCHABLE,
    build_report,
)
from aegis.reporting.json_report import write_json_report

from ..engine.helpers import run_fake

MODEL = {
    "app_id": "com.t",
    "start": "home",
    "screens": {
        "home": {
            "window": ".Main",
            "elements": [{"id": "go", "type": "button", "goto": "two"}, {"id": "boom", "type": "button"}],
        },
        "two": {"window": ".Two", "elements": [{"id": "x", "type": "button"}]},
        "never": {"window": ".Never"},
    },
    "bugs": [{"when": {"screen": "home", "tap": "boom"}, "then": "crash_managed"}],
}


def test_report_from_real_run(tmp_path: Path) -> None:
    run_dir = create_run_dir(tmp_path, "com.t", datetime(2026, 12, 9, 12, 0, 0))
    run_dir.write_manifest({"started_at": "2026-12-09T12:00:00+00:00"})
    result, _events, _ = run_fake(
        run_dir.root, MODEL, report_hook=lambda: write_json_report(build_report(run_dir), run_dir), seed=3
    )
    assert result.report_written
    report = json.loads(run_dir.report_json_path.read_text(encoding="utf-8"))
    assert report["schema_version"] == "1.0"
    assert report["fingerprint_version"] == FINGERPRINT_VERSION
    assert report["run"]["run_id"] == run_dir.run_id
    assert report["run"]["started_at"] == "2026-12-09T12:00:00+00:00"
    assert report["run"]["master_seed"] == 3
    assert report["run"]["app"]["app_id"] == "com.t"
    assert report["run"]["device"]["platform"] == "fake"
    summary = report["summary"]
    assert summary["actions"] == result.actions
    assert summary["declared_screens"] == 3
    assert summary["screen_coverage"] == round(2 / 3, 4)
    assert summary["crashes"] >= summary["unique_crashes"] == 1
    assert summary["findings_by_severity"] == {"high": 1}
    assert summary["peak_memory_kb"] is not None
    [finding] = report["findings"]
    assert finding["occurrences"] == summary["crashes"]
    assert finding["repro"]["replay_command"] == f"aegis replay {run_dir.root.name} --until F-0001"
    assert LIMITATION_FAKE in report["limitations"]
    assert LIMITATION_NO_NETWORK in report["limitations"]
    assert json.loads(run_dir.findings_path.read_text(encoding="utf-8"))[0]["finding_id"] == "F-0001"


def test_replay_command_hides_the_absolute_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    run_dir = create_run_dir(tmp_path / "reports", "com.t", datetime(2026, 12, 9, 12, 0, 0))
    run_fake(run_dir.root, MODEL, seed=3)

    def command() -> str:
        [finding] = build_report(run_dir).findings
        assert finding.repro is not None
        return finding.repro.replay_command

    assert command() == f"aegis replay {run_dir.root.name} --until F-0001"
    monkeypatch.chdir(tmp_path)
    assert command() == f"aegis replay {Path('reports') / run_dir.root.name} --until F-0001"


def test_report_from_partial_log(tmp_path: Path) -> None:
    run_dir = create_run_dir(tmp_path, "x", datetime(2026, 12, 9))
    clock = FakeClock()
    with EventWriter(run_dir.events_path, clock) as writer:
        writer.write("run_started", {"master_seed": 1, "platform": "android", "mode": "quick"})
        writer.write("technical", {"name": "max_findings_reached", "limit": 5})
        writer.write("technical", {"name": "strategy_fallback", "requested": "a", "used": "b"})
        writer.write("technical", {"name": "oracles_disabled", "oracles": ["CrashOracle"]})
        writer.write("technical", {"name": "engine_error", "error": "boom"})
        for attempt in (1, 2):  # aynı kopma iki kez: sınırlama bir kez yazılır
            writer.write("technical", {"name": "log_stream_restarted", "stream": "crash", "attempt": attempt})
        writer.write("technical", {"name": "exit_info_unavailable", "api_level": 29})
        clock.advance(2)
        writer.write("telemetry", {"snapshot": {"memory_kb": None}})
    report = build_report(run_dir)
    assert report.run.app is None
    assert report.run.started_at == ""
    assert report.run.duration_s == 2
    assert report.summary.screen_coverage is None
    notes = " ".join(report.limitations)
    for fragment in ("üst sınırı", "'a' henüz yok", "CrashOracle", "boom", "tamamlanmadı", "exit-info"):
        assert fragment in notes
    assert sum("log akışı (crash)" in n for n in report.limitations) == 1
    assert LIMITATION_FAKE not in report.limitations


def test_early_finish_noted(tmp_path: Path) -> None:
    run_dir = create_run_dir(tmp_path, "x", datetime(2026, 12, 9))
    with EventWriter(run_dir.events_path, FakeClock()) as writer:
        writer.write("run_finished", {"reason": "max_recoveries"})
    run_dir.manifest_path.write_text("[]", encoding="utf-8")
    report = build_report(run_dir)
    assert any("max_recoveries" in n for n in report.limitations)
    assert report.summary.findings_by_severity == {}
    assert Severity.HIGH not in report.summary.findings_by_severity


@pytest.mark.parametrize("reason", ["replay_complete", "replay_reproduced"])
def test_finished_replay_is_not_an_early_finish(tmp_path: Path, reason: str) -> None:
    run_dir = create_run_dir(tmp_path, "x", datetime(2026, 12, 9))
    with EventWriter(run_dir.events_path, FakeClock()) as writer:
        writer.write("run_finished", {"reason": reason})
    run_dir.manifest_path.write_text("[]", encoding="utf-8")
    assert not any("erken bitti" in n for n in build_report(run_dir).limitations)


def test_not_launchable_is_explained(tmp_path: Path) -> None:
    run_dir = create_run_dir(tmp_path, "x", datetime(2026, 12, 9))
    with EventWriter(run_dir.events_path, FakeClock()) as writer:
        writer.write("technical", {"name": "not_launchable", "error": "başlatıcı etkinliği yok"})
        writer.write("run_finished", {"reason": "not_launchable"})
    run_dir.manifest_path.write_text("[]", encoding="utf-8")
    report = build_report(run_dir)
    assert LIMITATION_NOT_LAUNCHABLE in report.limitations
    assert not any("erken bitti" in n for n in report.limitations)


@pytest.mark.parametrize(
    ("kapanis", "cokme", "not_var"),
    [(10, False, True), (9, False, False), (10, True, False)],
)
def test_app_that_keeps_closing_itself_is_noted(
    tmp_path: Path, kapanis: int, cokme: bool, not_var: bool
) -> None:
    run_dir = create_run_dir(tmp_path, "x", datetime(2026, 12, 9))
    with EventWriter(run_dir.events_path, FakeClock()) as writer:
        for _ in range(kapanis):
            if cokme:
                writer.write("device_event", {"event": {"type": "crash_native"}})
            writer.write("recovery", {"reason": "app_died", "step": "launch"})
        writer.write("recovery", {"reason": "stuck", "step": "back"})
    run_dir.manifest_path.write_text("[]", encoding="utf-8")
    notes = build_report(run_dir).limitations
    assert any(f"{kapanis} kez çökme kaydı olmadan kapandı" in n for n in notes) is not_var


def test_translated_app_is_noted(tmp_path: Path) -> None:
    run_dir = create_run_dir(tmp_path, "x", datetime(2026, 12, 9))
    with EventWriter(run_dir.events_path, FakeClock()) as writer:
        writer.write("technical", {"name": "translated_abi", "built_for": ["arm64-v8a"], "device": "x86_64"})
    run_dir.manifest_path.write_text("[]", encoding="utf-8")
    assert any("arm64-v8a için derlenmiş, cihaz x86_64" in n for n in build_report(run_dir).limitations)


def test_missing_hardware_is_noted(tmp_path: Path) -> None:
    run_dir = create_run_dir(tmp_path, "x", datetime(2026, 12, 25))
    with EventWriter(run_dir.events_path, FakeClock()) as writer:
        writer.write("technical", {"name": "missing_features", "features": ["android.hardware.nfc"]})
    run_dir.manifest_path.write_text("[]", encoding="utf-8")
    assert any("şart koşuyor (android.hardware.nfc)" in n for n in build_report(run_dir).limitations)
