"""OWASP MASWE eşlemesi ve rapor çıktılarında MASWE numarası."""

from __future__ import annotations

import json
import plistlib
from datetime import datetime
from pathlib import Path

import pytest
from typer.testing import CliRunner

from aegis.cli.app import app
from aegis.core.clock import FakeClock
from aegis.core.events import EventReader, EventWriter
from aegis.core.findings import Confidence, Finding, FindingCategory, Severity
from aegis.core.maswe import mapped_rules, maswe_for
from aegis.core.rundir import RunDir, create_run_dir
from aegis.core.severity import load_severity_rules
from aegis.reporting.builder import build_report
from aegis.reporting.html_report import render_html
from aegis.reporting.sarif import build_sarif

REPO = Path(__file__).resolve().parents[3]


def _write_cleartext_run(tmp_path: Path, platform: str | None) -> RunDir:
    """Tek bir NET-CLEAR-001 bulgusu içeren küçük bir olay günlüğü yazar."""
    run_dir = create_run_dir(tmp_path, "com.t", datetime(2026, 12, 9))
    finding = Finding(
        finding_id="F-0001",
        fingerprint="fp0001",
        rule_id="NET-CLEAR-001",
        title="Şifresiz HTTP trafiği",
        category=FindingCategory.NETWORK,
        severity=Severity.MEDIUM,
        confidence=Confidence.CONFIRMED,
        description="Uygulama şifresiz HTTP isteği gönderdi.",
        first_seen_seq=2,
    )
    started_data: dict[str, str] = {"platform": platform} if platform is not None else {}
    with EventWriter(run_dir.events_path, FakeClock()) as writer:
        writer.write("run_started", started_data)
        writer.write("finding", {"new": True, "finding": finding.model_dump(mode="json")})
    return run_dir


@pytest.mark.parametrize(
    ("rule_id", "platform", "expected"),
    [
        ("NET-CLEAR-001", "android", "MASWE-0026"),
        ("STATIC-AND-CODE-009", "android", "MASWE-0001"),
        ("STATIC-AND-012", "android", "MASWE-0041"),
        ("STATIC-AND-011", "android", "MASWE-0042"),
        ("CMP-PROV-001", "android", "MASWE-0018"),
        ("CMP-CRASH-001", "android", "MASWE-0050"),
        ("DL-REDIR-001", "android", "MASWE-0029"),
        ("PRIV-LOG-001", "android", "MASWE-0005"),
        ("STATIC-AND-NSC-004-EXPIRED", "android", "MASWE-0028"),
        ("STATIC-IOS-005", "ios", "MASWE-0063"),
        ("STATIC-IOS-001", "ios", "MASWE-0026"),
    ],
)
def test_mapped_mobile_rules(rule_id: str, platform: str, expected: str) -> None:
    """Android ve iOS kuralları beklenen MASWE numarasını döndürür."""
    assert maswe_for(rule_id, platform) == expected


@pytest.mark.parametrize("platform", ["android", "ios"])
@pytest.mark.parametrize(
    ("rule_id", "expected"),
    [
        ("STATIC-SECRET-AWS", "MASWE-0004"),
        ("STATIC-SECRET-GENERIC", "MASWE-0004"),
        ("STATIC-SECRET-FIREBASE-URL", None),
    ],
)
def test_secret_pattern_rules(rule_id: str, platform: str, expected: str | None) -> None:
    """Sır desenleri MASWE-0004 alır; Firebase URL kuralı hariç tutulur."""
    assert maswe_for(rule_id, platform) == expected


@pytest.mark.parametrize(
    "rule_id",
    [
        "STAB-CRASH-001",
        "UX-A11Y-001",
        "AUTHZ-IDOR-001",
        "NET-5XX-002",
        "NET-TLS-001",
        "STATIC-AND-NSC-004",
        "PRIV-STORE-002",
        "PRIV-LOG-003",
        "STATIC-AND-SIG-001",
        "YOK-001",
    ],
)
def test_unmapped_android_rules(rule_id: str) -> None:
    """Karşılığı olmayan ya da bilinmeyen kurallar Android'de None döndürür."""
    assert maswe_for(rule_id, "android") is None


@pytest.mark.parametrize("platform", ["windows", "fake", None])
@pytest.mark.parametrize("rule_id", ["NET-CLEAR-001", "STATIC-SECRET-AWS"])
def test_non_mobile_or_missing_platform_returns_none(rule_id: str, platform: str | None) -> None:
    """Mobil dışındaki ya da bilinmeyen platformda MASWE numarası verilmez."""
    assert maswe_for(rule_id, platform) is None


def test_mapped_rules_are_defined_in_severity_rules() -> None:
    """Eşlenen her kural (joker dahil) severity_rules.yaml içinde tanımlıdır."""
    defined = set(load_severity_rules(REPO / "config" / "severity_rules.yaml").rule_ids())
    mapped = mapped_rules()
    assert mapped
    assert mapped <= defined


@pytest.mark.parametrize(
    ("platform", "expected"),
    [("android", "MASWE-0026"), ("windows", None), (None, None)],
)
def test_report_sarif_and_html_include_maswe_only_for_mobile(
    tmp_path: Path, platform: str | None, expected: str | None
) -> None:
    """Rapor, SARIF ve HTML çıktıları MASWE numarasını yalnızca mobil platformda içerir."""
    run_dir = _write_cleartext_run(tmp_path, platform)
    report = build_report(run_dir)
    assert report.findings[0].maswe == expected

    sarif = build_sarif(report, run_dir)
    [rule] = sarif["runs"][0]["tool"]["driver"]["rules"]
    tags: list[str] = rule["properties"]["tags"]
    html = render_html(report, run_dir)

    if expected is not None:
        assert expected in tags
        assert expected in html
    else:
        assert not any("MASWE-" in tag for tag in tags)
        assert "MASWE-" not in json.dumps(sarif)
        assert "MASWE-" not in html


def test_static_cli_records_ios_platform(tmp_path: Path) -> None:
    """`aegis static` komutu iOS .app klasöründe run_started olayına 'ios' yazar."""
    bundle = tmp_path / "Mini.app"
    bundle.mkdir()
    info = {
        "CFBundleIdentifier": "com.example.mini",
        "CFBundleExecutable": "Mini",
        "CFBundleShortVersionString": "1.0",
    }
    (bundle / "Info.plist").write_bytes(plistlib.dumps(info))
    out_dir = tmp_path / "runs"

    result = CliRunner().invoke(
        app,
        ["static", "--artifact", str(bundle), "--out", str(out_dir), "--format", "json"],
    )

    assert result.exit_code == 0, result.output
    [run_root] = [p for p in out_dir.iterdir() if p.is_dir()]
    started = next(e for e in EventReader(run_root / "events.jsonl") if e.kind == "run_started")
    assert started.data["platform"] == "ios"
