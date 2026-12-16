from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import pytest
import yaml

from aegis.core.errors import ConfigError
from aegis.core.findings import Severity
from aegis.core.registry import Registry
from aegis.core.rundir import RunDir, create_run_dir, find_unfinished_runs, safe_app_id
from aegis.core.severity import SeverityRules, load_severity_rules

REPO = Path(__file__).resolve().parents[3]
NOW = datetime(2026, 12, 9, 14, 30, 5)


# ---------------------------------------------------------------- rundir
def test_create_run_dir_layout_and_collisions(tmp_path: Path) -> None:
    first = create_run_dir(tmp_path / "reports", "com.aegis.target", NOW)
    assert first.run_id == "com.aegis.target_20261209T143005"
    assert first.evidence_dir.is_dir()
    second = create_run_dir(tmp_path / "reports", "com.aegis.target", NOW)
    third = create_run_dir(tmp_path / "reports", "com.aegis.target", NOW)
    assert (second.run_id, third.run_id) == (f"{first.run_id}_2", f"{first.run_id}_3")
    names = {
        p.name
        for p in (
            first.manifest_path,
            first.events_path,
            first.findings_path,
            first.guard_path,
            first.log_path,
            first.static_dir,
            first.network_dir,
            first.report_json_path,
            first.report_html_path,
            first.report_sarif_path,
            first.junit_path,
        )
    }
    assert names == {
        "run.json",
        "events.jsonl",
        "findings.json",
        "device_state_guard.json",
        "aegis.log",
        "static",
        "network",
        "report.json",
        "report.html",
        "report.sarif",
        "junit.xml",
    }


def test_safe_app_id() -> None:
    assert safe_app_id("..\\evil/../x y") == "evil_.._x_y"
    assert safe_app_id("///") == "app"


def test_write_manifest_atomic(tmp_path: Path) -> None:
    run = create_run_dir(tmp_path, "app", NOW)
    run.write_manifest({"master_seed": 42, "path": Path("a")})
    assert json.loads(run.manifest_path.read_text(encoding="utf-8")) == {"master_seed": 42, "path": "a"}
    assert not list(run.root.glob("*.tmp"))


def _events(run: RunDir, *kinds: str, partial: bool = False) -> None:
    lines = [
        json.dumps({"v": 1, "seq": i + 1, "ts": 0.0, "kind": k, "data": {}}) for i, k in enumerate(kinds)
    ]
    text = "\n".join(lines) + "\n" + ('{"v":1,"seq":99' if partial else "")
    run.events_path.write_text(text, encoding="utf-8")


def test_find_unfinished_runs(tmp_path: Path) -> None:
    assert find_unfinished_runs(tmp_path / "missing") == []
    done = create_run_dir(tmp_path, "done", NOW)
    _events(done, "run_started", "run_finished", partial=True)  # yarım son satır göz ardı edilir
    crashed = create_run_dir(tmp_path, "crashed", NOW)
    _events(crashed, "run_started", "action_performed")
    unrestored = create_run_dir(tmp_path, "guard", NOW)
    _events(unrestored, "run_started", "run_finished")
    unrestored.guard_path.write_text('{"restored": false}', encoding="utf-8")
    corrupt_guard = create_run_dir(tmp_path, "corrupt", NOW)
    _events(corrupt_guard, "run_started", "run_finished")
    corrupt_guard.guard_path.write_text("{", encoding="utf-8")
    restored = create_run_dir(tmp_path, "restored", NOW)
    _events(restored, "run_finished")
    restored.guard_path.write_text('{"restored": true}', encoding="utf-8")
    create_run_dir(tmp_path, "noevents", NOW)  # events.jsonl yok → koşu hiç başlamamış, listelenmez
    empty = create_run_dir(tmp_path, "empty", NOW)
    empty.events_path.write_text("", encoding="utf-8")

    unfinished = {r.root.name.split("_")[0] for r in find_unfinished_runs(tmp_path)}
    assert unfinished == {"crashed", "guard", "corrupt", "empty"}


def test_windows_guard_marks_run_unfinished(tmp_path: Path) -> None:
    run = create_run_dir(tmp_path, "windows", NOW)
    _events(run, "run_started", "run_finished")
    run.windows_guard_path.write_text('{"entries": [{"seq": 1}], "restored": false}', encoding="utf-8")
    assert not run.is_finished()
    run.windows_guard_path.write_text('{"entries": [{"seq": 1}], "restored": true}', encoding="utf-8")
    assert run.is_finished()


# ---------------------------------------------------------------- registry
def test_registry() -> None:
    reg: Registry[type] = Registry("strateji")

    @reg.register("random_walk")
    class RandomWalk:
        pass

    assert reg.get("random_walk") is RandomWalk
    assert "random_walk" in reg
    assert len(reg) == 1
    assert reg.names() == ["random_walk"]
    with pytest.raises(ValueError, match="zaten"):
        reg.add("random_walk", int)
    with pytest.raises(ValueError, match="geçersiz"):
        reg.add(" x", int)
    with pytest.raises(ConfigError, match="random_walk"):
        reg.get("unvisited_first")
    empty: Registry[int] = Registry("oracle")
    with pytest.raises(ConfigError, match=r"\(yok\)"):
        empty.get("x")


# ---------------------------------------------------------------- severity
def test_repo_severity_rules_cover_expected_findings() -> None:
    rules = load_severity_rules(REPO / "config" / "severity_rules.yaml")
    expected = yaml.safe_load(
        (REPO / "test-targets" / "android" / "AegisTarget" / "expected_findings.yaml").read_text(
            encoding="utf-8"
        )
    )
    rule_ids = {
        item["rule_id"]
        for section in expected.values()
        if isinstance(section, list)
        for item in section
        if isinstance(item, dict) and "rule_id" in item
    }
    assert rule_ids, "expected_findings.yaml'dan kural okunamadı"
    missing = sorted(r for r in rule_ids if r not in rules)
    assert not missing, f"severity_rules.yaml'da eksik: {missing}"


def test_severity_lookup_precedence() -> None:
    rules = SeverityRules(
        {
            "STATIC-SECRET-*": Severity.HIGH,
            "STATIC-SECRET-AWS-*": Severity.CRITICAL,
            "STATIC-SECRET-GENERIC": Severity.LOW,
        }
    )
    assert rules.severity_for("STATIC-SECRET-GENERIC") == Severity.LOW
    assert rules.severity_for("STATIC-SECRET-AWS-KEY") == Severity.CRITICAL
    assert rules.severity_for("STATIC-SECRET-SLACK") == Severity.HIGH
    with pytest.raises(KeyError, match="NOPE"):
        rules.severity_for("NOPE")
    assert "NOPE" not in rules
    assert 5 not in rules
    assert rules.rule_ids() == ["STATIC-SECRET-*", "STATIC-SECRET-AWS-*", "STATIC-SECRET-GENERIC"]


@pytest.mark.parametrize(
    ("text", "fragment"),
    [
        ("version: 2\nrules: {}\n", "beklenen biçim"),
        ("rules: {A: high}\n", "beklenen biçim"),
        ("version: 1\nrules: {A: severe}\n", "geçersiz şiddet"),
        ("version: 1\nrules: [\n", "YAML"),
    ],
)
def test_severity_file_errors(tmp_path: Path, text: str, fragment: str) -> None:
    path = tmp_path / "s.yaml"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(ConfigError, match=fragment):
        load_severity_rules(path)


def test_severity_file_missing(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="bulunamadı"):
        load_severity_rules(tmp_path / "yok.yaml")
    ok = tmp_path / "ok.yaml"
    ok.write_text("version: 1\nrules: {A-1: HIGH}\n", encoding="utf-8")
    assert load_severity_rules(ok).severity_for("A-1") == Severity.HIGH
