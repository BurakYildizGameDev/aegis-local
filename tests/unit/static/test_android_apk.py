"""Gerçek APK üzerinde analizör ve `aegis static` (AegisTarget derlenmişse; CI'da APK yok → atlanır).

T13 (allowBackup), T14 (ExportedDebugActivity), T15 (strings.xml'de sahte AWS anahtarı) ve exported
provider bulunmalı; `full` derinlikte zaman sınırı kısmi sonuç + sınırlama vermeli."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from aegis.cli.app import app
from aegis.core.config import StaticSection
from aegis.static.android_apk import AndroidApkAnalyzer
from aegis.static.base import StaticContext

APK = (
    Path(__file__).resolve().parents[3]
    / "test-targets/android/AegisTarget/app/build/outputs/apk/debug/app-debug.apk"
)
pytestmark = pytest.mark.skipif(not APK.is_file(), reason="AegisTarget APK derlenmemiş")


def test_manifest_depth_finds_t13_t14_t15() -> None:
    result = AndroidApkAnalyzer().analyze(APK, StaticContext())
    rules = {f.candidate.rule_id: f for f in result.findings}
    assert "STATIC-AND-002" in rules  # T13
    assert rules["STATIC-AND-004-SENSITIVE"].location.element.endswith("ExportedDebugActivity")  # T14
    assert rules["STATIC-SECRET-AWS"].location.element == "string aws_access_key_id"  # T15
    assert "STATIC-AND-007" in rules
    assert not any(r.startswith("STATIC-AND-CODE") for r in rules)
    assert result.complete
    assert result.stats["manifest_s"] < 15
    hints = result.hints
    assert "notes://open/*" in hints.deep_link_patterns
    assert "com.aegis.target.ExportedDebugActivity" in hints.declared_screens
    names = {c.name for c in hints.exported_components}
    assert {"com.aegis.target.ExportedDebugActivity", "com.aegis.target.NotesProvider"} <= names
    assert [c.value for c in hints.input_constants] == ["boom", "boom: aborting"]  # T04, libaegisnative.so


@pytest.mark.timeout(300)
def test_full_depth_adds_compared_constants() -> None:
    result = AndroidApkAnalyzer().analyze(APK, StaticContext(StaticSection(depth="full")))
    found = {c.value: c.source for c in result.hints.input_constants}
    assert found["boom"] == "native"
    assert found["demo@aegis.test"] == "dex"
    assert len(found) < 20  # kütüphane kodu sözlüğe girmez


def test_full_depth_timeout_gives_partial_result() -> None:
    cfg = StaticSection(depth="full", timeout_s=1.0)
    result = AndroidApkAnalyzer().analyze(APK, StaticContext(cfg))
    assert not result.complete
    assert any("zaman sınırını aştı" in note for note in result.limitations)
    assert "STATIC-SECRET-AWS" in {f.candidate.rule_id for f in result.findings}  # manifest kısmı tam


@pytest.mark.timeout(300)
def test_cli_static_full(tmp_path: Path) -> None:
    out = CliRunner().invoke(
        app,
        [
            "static",
            "--artifact",
            str(APK),
            "--depth",
            "full",
            "-f",
            "json,sarif",
            "--suggest-scope",
            "--out",
            str(tmp_path),
            "--fail-on",
            "none",
        ],
    )
    assert out.exit_code == 0, out.output
    run = next(tmp_path.iterdir())
    report = json.loads((run / "report.json").read_text(encoding="utf-8"))
    rules = {f["rule_id"] for f in report["findings"]}
    assert {"STATIC-AND-002", "STATIC-AND-004-SENSITIVE", "STATIC-SECRET-AWS", "STATIC-AND-CODE-012"} <= rules
    hints = json.loads((run / "static" / "hints.json").read_text(encoding="utf-8"))
    debug = next(c for c in hints["exported_components"] if c["name"].endswith("ExportedDebugActivity"))
    assert debug["extra_keys"] == ["user_id"]
    notes = next(c for c in hints["exported_components"] if c["name"].endswith("NotesProvider"))
    assert notes["provider_paths"] == ["notes", "notes/#"]
    assert (run / "report.sarif").is_file()
    assert (run / "scope.suggested.yaml").read_text(encoding="utf-8").startswith("# scope.yaml TASLAĞI")
    assert "AKIA4AEGISX7Q2LMN8RT" not in (run / "report.json").read_text(encoding="utf-8")
