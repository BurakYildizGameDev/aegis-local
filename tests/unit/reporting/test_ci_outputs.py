"""JUnit, bulgu bastırma, çıkış kodları (A16, ADR 0035)."""

from __future__ import annotations

import datetime as dt
import json
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from aegis.cli import app as cli
from aegis.cli.commands.replay import compare
from aegis.core.errors import ConfigError
from aegis.core.findings import Confidence, Finding, FindingCategory, Severity
from aegis.core.report import Report, ReportRun
from aegis.core.rundir import RunDir
from aegis.core.suppressions import SuppressedFinding, SuppressionFile, load_suppressions, split
from aegis.reporting.builder import build_report
from aegis.reporting.html_report import render_html
from aegis.reporting.junit import build_junit
from aegis.reporting.sarif import build_sarif

FAKE_APP = Path(__file__).resolve().parents[2] / "fixtures" / "fake_apps" / "notes.yaml"
TODAY = dt.date(2026, 12, 14)


def finding(number: int = 1, rule: str = "STAB-CRASH-001", **kw: Any) -> Finding:
    return Finding(
        **{
            "finding_id": f"F-{number:04d}",
            "fingerprint": f"parmakizi{number:04d}",
            "rule_id": rule,
            "title": f"başlık {number}",
            "category": FindingCategory.STABILITY,
            "severity": Severity.HIGH,
            "confidence": Confidence.CONFIRMED,
            "description": "açıklama",
            "first_seen_seq": number,
            **kw,
        }
    )


def report(*findings: Finding, reason: str = "budget_exhausted", mode: str = "standard", **kw: Any) -> Report:
    run = ReportRun(
        run_id="r", started_at="", duration_s=12.5, mode=mode, master_seed=1, tool_version="1", reason=reason
    )
    return Report(run=run, findings=findings, limitations=("sınır",), **kw)


def rules(*items: dict[str, Any]) -> SuppressionFile:
    return SuppressionFile.model_validate({"suppressions": items})


@pytest.mark.parametrize("reason", ["replay_complete", "replay_reproduced"])
def test_finished_replay_is_no_error_but_claims_no_category(reason: str) -> None:
    """Yeniden oynatma planlandığı gibi bitti: hata değil. Ama kategoriler taranmadı: "geçti" de denmez."""
    suite = ET.fromstring(build_junit(report(reason=reason), Severity.HIGH))
    assert not suite.findall(".//error")
    cases = [c for c in suite.iter("testcase") if c.get("classname") != "aegis.run"]
    assert cases
    assert all(c.find("skipped") is not None for c in cases)


# ---------------------------------------------------------------- bastırma
def test_suppression_by_rule_text_and_fingerprint() -> None:
    found = [finding(1), finding(2, "STATIC-AND-011"), finding(3, "STATIC-AND-CODE-004"), finding(4)]
    file = rules(
        {"rule": "STATIC-AND-CODE-*", "reason": "a"},
        {"fingerprint": "parmakizi0004", "reason": "b"},
        {"rule": "STAB-CRASH-001", "match": "başka metin", "reason": "c"},
    )
    open_, hidden, stale = split(found, file, TODAY)
    assert [f.finding_id for f in open_] == ["F-0001", "F-0002"]
    assert [(s.finding.finding_id, s.reason) for s in hidden] == [("F-0003", "a"), ("F-0004", "b")]
    assert stale == []


@pytest.mark.parametrize(("expires", "open_count"), [("2026-12-14", 0), ("2026-12-13", 1)])
def test_expiry_day_is_inclusive(expires: str, open_count: int) -> None:
    file = rules({"rule": "STAB-*", "reason": "geçici", "expires": expires})
    open_, _, stale = split([finding(1), finding(2)][:1], file, TODAY)
    assert len(open_) == open_count
    assert len(stale) == open_count


@pytest.mark.parametrize(
    "text",
    [
        "suppressions: [{rule: STAB-CRASH-001}]",  # gerekçesiz
        "suppressions: [{rule: STAB-CRASH-001, reason: '  '}]",
        "suppressions: [{reason: x}]",
        "suppressions: [{rule: A, fingerprint: abcdefghij, reason: x}]",
        "suppressions: [{rule: '*', reason: x}]",  # her şeyi gizler
        "suppressions: [{rule: A, reason: x, expiry: 2026-01-01}]",  # yazım hatası
        "suppressions: [{",
    ],
)
def test_invalid_file_is_rejected(tmp_path: Path, text: str) -> None:
    path = tmp_path / "s.yaml"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(ConfigError):
        load_suppressions(path)


def test_example_file_is_valid() -> None:
    example = Path(__file__).resolve().parents[3] / "config" / "suppressions.example.yaml"
    assert len(load_suppressions(example).suppressions) == 2


def test_diff_does_not_call_a_suppressed_finding_closed() -> None:
    before = report(finding(1), finding(2))
    after = report(
        suppressed=(
            SuppressedFinding(finding=finding(1), reason="x"),
            SuppressedFinding(finding=finding(9), reason="y"),
        )
    )
    result = compare(before, after)
    ids = {k: [r["finding_id"] for r in result[k]] for k in ("new", "closed", "persisting", "suppressed")}
    assert ids == {"new": [], "closed": ["F-0002"], "persisting": [], "suppressed": ["F-0001", "F-0009"]}
    assert [r["finding_id"] for r in compare(after, before)["persisting"]] == ["F-0001"]


# ---------------------------------------------------------------- JUnit
def cases(xml: str) -> dict[str, str]:
    """test → geçti / failure / skipped / error"""
    out = {}
    for case in ET.fromstring(xml).iter("testcase"):
        child = next(iter(case), None)
        out[f"{case.get('classname')}|{case.get('name')}"] = "geçti" if child is None else child.tag
    return out


def test_junit_failures_by_threshold() -> None:
    built = report(
        finding(1),
        finding(2),
        finding(3, severity=Severity.LOW),
        suppressed=(SuppressedFinding(finding=finding(4), reason="bilinen"),),
    )
    xml = build_junit(built, Severity.HIGH)
    found = cases(xml)
    assert [k for k, v in found.items() if v == "failure"] == [
        "aegis.stability|STAB-CRASH-001: başlık 1 [parmakizi0001]",
        "aegis.stability|STAB-CRASH-001: başlık 2 [parmakizi0002]",
    ]
    assert "aegis.stability|kararlılık" not in found
    assert found["aegis.stability|STAB-CRASH-001: başlık 4 [parmakizi0004]"] == "skipped"
    assert found["aegis.run|koşu tamamlandı"] == "geçti"
    assert "F-0003" in (ET.fromstring(xml).findtext(".//system-out") or "")
    suite = ET.fromstring(xml).find("testsuite")
    assert suite is not None
    assert (suite.get("tests"), suite.get("failures")) == (str(len(found)), "2")
    assert suite.get("skipped") == str(sum(v == "skipped" for v in found.values()))
    assert "failure" not in cases(build_junit(built, None)).values()


def test_untested_area_is_not_a_pass() -> None:
    """Ağ yakalama kapalıyken `ağ: geçti` yazmak yanlış güven verirdi."""
    found = cases(build_junit(report(), Severity.HIGH))
    assert found["aegis.stability|kararlılık"] == "geçti"
    assert {found[f"aegis.{k}"] for k in ("network|ağ", "authz|yetkilendirme")} == {"skipped"}
    assert found["aegis.static_security|statik güvenlik"] == "skipped"
    full = report(static={"depth": "manifest"}, network={"flows": 4, "authz": {"tested": 2}})
    found = cases(build_junit(full, Severity.HIGH))
    assert {found[f"aegis.{k}"] for k in ("network|ağ", "authz|yetkilendirme")} == {"geçti"}
    only_static = cases(build_junit(report(mode="static", reason="static_complete", static={"a": 1}), None))
    assert [k for k, v in only_static.items() if v == "geçti"] == [
        "aegis.run|koşu tamamlandı",
        "aegis.static_security|statik güvenlik",
    ]


@pytest.mark.parametrize("reason", ["error", "interrupted", "preflight_blocked", ""])
def test_unfinished_run_is_an_error(reason: str) -> None:
    found = cases(build_junit(report(reason=reason), Severity.HIGH))
    assert found.pop("aegis.run|koşu tamamlandı") == "error"
    assert set(found.values()) == {"skipped"}


def test_junit_survives_hostile_text() -> None:
    nasty = "a\x00b\x1b[31m]]><script>&\ud800"
    xml = build_junit(report(finding(1, title=nasty, description=nasty)), Severity.HIGH)
    case = next(
        c for c in ET.fromstring(xml.encode("utf-8")).iter("testcase") if c.find("failure") is not None
    )
    assert "<script>&" in (case.get("name") or "")


# ---------------------------------------------------------------- komutlar
def invoke(*args: str) -> Any:
    return CliRunner().invoke(cli.app, list(args))


def fake_run(tmp_path: Path, *extra: str) -> tuple[Any, RunDir]:
    result = invoke(
        "run",
        "-p",
        "fake",
        "-a",
        str(FAKE_APP),
        "-d",
        "60",
        "--seed",
        "1",
        "-o",
        str(tmp_path / "out"),
        *extra,
    )
    return result, RunDir(next((tmp_path / "out").iterdir()))


def test_suppressed_findings_do_not_fail_the_run(tmp_path: Path) -> None:
    result, run = fake_run(tmp_path, "--format", "junit,sarif")
    assert result.exit_code == 1, result.output
    assert "failure" in cases(run.junit_path.read_text(encoding="utf-8")).values()
    assert run.report_sarif_path.is_file()
    assert run.report_json_path.is_file()  # diff için her zaman
    assert not run.report_html_path.is_file()
    first = build_report(run)
    path = tmp_path / "s.yaml"
    prefixes = sorted({f.rule_id.split("-")[0] for f in first.findings})
    path.write_text(
        json.dumps({"suppressions": [{"rule": f"{p}-*", "reason": "kabul edildi"} for p in prefixes]}),
        encoding="utf-8",
    )
    result, run = fake_run(tmp_path / "b", "--suppressions", str(path), "--format", "json,html,sarif,junit")
    assert result.exit_code == 0, result.output
    assert "[bastırıldı]" in result.output
    built = build_report(run)  # kurallar koşu dizininde: yeniden üretilen rapor aynı
    assert built.findings == ()
    assert len(built.suppressed) == len(first.findings)
    assert built.summary.findings_by_severity == {}
    assert built.summary.unique_crashes == first.summary.unique_crashes  # olgular gizlenmez
    assert "Bastırılan bulgular" in render_html(built, run)
    sarif = build_sarif(built, run)["runs"][0]
    assert sarif["results"] == []
    assert len(sarif["properties"]["suppressed"]) == len(first.findings)


def test_expired_suppression_is_explained(tmp_path: Path) -> None:
    path = tmp_path / "s.yaml"
    path.write_text("suppressions: [{rule: STAB-*, reason: geçici, expires: 2020-01-01}]", encoding="utf-8")
    result, run = fake_run(tmp_path, "--suppressions", str(path))
    assert result.exit_code == 1
    assert any("Süresi dolan bastırma" in note and "geçici" in note for note in build_report(run).limitations)


def test_bad_arguments_fail_before_the_run(tmp_path: Path) -> None:
    base = ("run", "-p", "fake", "-a", str(FAKE_APP), "-o", str(tmp_path / "out"))
    for extra in (("--format", "pdf"), ("--suppressions", str(tmp_path / "yok.yaml"))):
        assert invoke(*base, *extra).exit_code == 3
    assert not (tmp_path / "out").exists()


def test_report_command_applies_suppressions(tmp_path: Path) -> None:
    _, run = fake_run(tmp_path, "--fail-on", "none")
    path = tmp_path / "s.yaml"
    path.write_text("suppressions: [{rule: STAB-*, reason: sonradan}]", encoding="utf-8")
    result = invoke("report", str(run.root), "-f", "json,junit", "--suppressions", str(path))
    assert result.exit_code == 0, result.output
    assert "sonradan" in run.junit_path.read_text(encoding="utf-8")
    assert json.loads(run.report_json_path.read_text(encoding="utf-8"))["suppressed"]


def test_unexpected_error_is_not_reported_as_a_finding(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken() -> None:
        raise RuntimeError("beklenmedik")

    monkeypatch.setattr(cli, "app", broken)
    with pytest.raises(SystemExit) as caught:
        cli.main()
    assert caught.value.code == 2
