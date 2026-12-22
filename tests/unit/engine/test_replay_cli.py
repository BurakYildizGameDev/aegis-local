"""A10 CLI (fake platform): `aegis run` → `aegis replay --until` (deneme oranı) → `aegis minimize` (özgün
koşuya `finding_minimized` eklenir, rapor güncellenir, koşu bitmiş sayılır) → `aegis diff` (düzeltilmiş
modelle karşılaştırmada hata "kapanan")."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import yaml
from typer.testing import CliRunner

from aegis.cli.app import app
from aegis.cli.commands import replay as replay_mod
from aegis.core.clock import FakeClock
from aegis.core.errors import DriverTimeout
from aegis.core.events import EventReader
from aegis.core.rundir import RunDir
from aegis.drivers.fake.app_model import load_app_model
from aegis.drivers.fake.driver import FakeDriver
from aegis.reporting.builder import build_report

REPO = Path(__file__).resolve().parents[3]
NOTES = REPO / "tests" / "fixtures" / "fake_apps" / "notes.yaml"
runner = CliRunner()


def _run(model: Path, out: Path, seed: int = 4) -> RunDir:
    result = runner.invoke(
        app,
        [
            "run",
            "--platform",
            "fake",
            "--artifact",
            str(model),
            "--duration",
            "120",
            "--seed",
            str(seed),
            "--out",
            str(out),
            "--fail-on",
            "none",
        ],
    )
    assert result.exit_code == 0, result.output
    [root] = [p for p in out.iterdir() if p.is_dir()]
    return RunDir(root)


def _crash(run: RunDir) -> dict:  # type: ignore[type-arg]
    findings = json.loads(run.findings_path.read_text(encoding="utf-8"))
    return next(
        f
        for f in findings
        if f["rule_id"] == "STAB-CRASH-001" and "title too long" in f["description"] + f["title"]
    )


def test_replay_minimize_and_diff_end_to_end(tmp_path: Path) -> None:
    original = _run(NOTES, tmp_path / "orig")
    crash = _crash(original)
    fid = crash["finding_id"]

    rep = runner.invoke(
        app, ["replay", str(original.root), "--until", fid, "--attempts", "2", "--out", str(tmp_path / "rep")]
    )
    assert rep.exit_code == 0, rep.output
    assert f"{fid}: 2/2 denemede yeniden üretildi" in rep.output
    replays = sorted(p for p in (tmp_path / "rep").iterdir() if p.is_dir())
    assert len(replays) == 2
    replay_report = json.loads(RunDir(replays[0]).report_json_path.read_text(encoding="utf-8"))
    assert replay_report["replay"]["reproduced"] is True
    assert replay_report["replay"]["target"]["finding_id"] == fid
    manifest = json.loads(RunDir(replays[0]).manifest_path.read_text(encoding="utf-8"))
    assert manifest["replay_of"] == original.root.name or manifest["replay_of"]

    mini = runner.invoke(
        app, ["minimize", str(original.root), "--finding", fid, "--out", str(tmp_path / "min")]
    )
    assert mini.exit_code == 0, mini.output
    events = list(EventReader(original.events_path))
    assert events[-1].kind == "finding_minimized"
    assert events[-2].kind == "run_finished"
    assert original.is_finished()  # koşu sonrası ek bitmişliği bozmaz
    updated = _crash(original)
    assert updated["repro"]["minimized"] is True
    assert len(updated["repro"]["action_ids"]) < len(crash["repro"]["action_ids"])
    html = original.report_html_path.read_text(encoding="utf-8")
    assert "Minimal adımlar" in html
    assert "küçültüldü" in html
    replay_html = RunDir(replays[0]).report_html_path.read_text(encoding="utf-8")
    assert "<h2>Replay</h2>" in replay_html
    assert "<b>evet</b>" in replay_html
    record = json.loads(next((tmp_path / "min").glob("*/minimize.json")).read_text(encoding="utf-8"))
    assert record["attempts"] <= 30
    assert record["minimal_action_ids"] == updated["repro"]["action_ids"]

    same = runner.invoke(app, ["diff", str(original.root), str(replays[0])])
    assert same.exit_code == 0, same.output
    assert "SÜREN" in same.output

    fixed_model = yaml.safe_load(NOTES.read_text(encoding="utf-8"))
    fixed_model["bugs"] = [b for b in fixed_model["bugs"] if b.get("id") != "T01"]
    fixed_path = tmp_path / "notes_fixed.yaml"
    fixed_path.write_text(yaml.safe_dump(fixed_model, allow_unicode=True), encoding="utf-8")
    fixed = _run(fixed_path, tmp_path / "fixed")
    out_json = tmp_path / "diff.json"
    d = runner.invoke(
        app, ["diff", str(original.root), str(fixed.root), "--json", str(out_json), "--fail-on-new"]
    )
    assert d.exit_code == 0, d.output
    result = json.loads(out_json.read_text(encoding="utf-8"))
    assert crash["fingerprint"] in {r["fingerprint"] for r in result["closed"]}
    assert crash["fingerprint"] not in {r["fingerprint"] for r in result["persisting"]}


def test_replay_errors(tmp_path: Path) -> None:
    original = _run(NOTES, tmp_path / "orig")
    unknown = runner.invoke(
        app, ["replay", str(original.root), "--until", "F-9999", "--out", str(tmp_path / "x")]
    )
    assert unknown.exit_code == 3
    assert "F-9999" in unknown.output
    missing = runner.invoke(app, ["replay", str(tmp_path / "yok")])
    assert missing.exit_code == 3


def test_attempts_that_never_ran_are_not_counted(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Cihaz hatasıyla başlayamayan deneme "yeniden üretilmedi" sayılırsa bulgu kararsız sanılır."""
    original = _run(NOTES, tmp_path / "orig")
    fid = _crash(original)["finding_id"]
    setup, broken = FakeDriver.setup, [True, False, True, True]

    def flaky(self: FakeDriver, *args: Any) -> Any:
        if broken.pop(0):
            raise DriverTimeout("adb zaman aşımı")
        return setup(self, *args)

    monkeypatch.setattr(FakeDriver, "setup", flaky)
    command = ["replay", str(original.root), "--until", fid, "--attempts", "2", "--out", str(tmp_path / "r")]
    mixed = runner.invoke(app, command)
    assert mixed.exit_code == 0, mixed.output
    assert f"{fid}: 1/1 denemede yeniden üretildi (1 deneme hatayla yarım kaldı, sayılmadı)" in mixed.output
    none = runner.invoke(app, command)
    assert none.exit_code == 2, none.output  # hiçbir deneme çalışmadı: sonuç yok, araç hatası


def test_windows_run_is_replayed_with_consent_and_recorded_app_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """(W10) Windows koşusu Android sanılıyor, replay ve küçültme APK okumaya çalışırken düşüyordu."""
    original = _run(NOTES, tmp_path / "orig")
    fid = _crash(original)["finding_id"]
    manifest = json.loads(original.manifest_path.read_text(encoding="utf-8"))
    manifest.update({"platform": "windows", "app_id": "Notlar.exe"})
    original.manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    asked: list[Any] = []

    def plan(artifact: Path, app_id: str | None, launch: str) -> SimpleNamespace:
        asked.append((artifact, app_id))
        return SimpleNamespace(app_name="notlar", exe=artifact)

    def driver(config: Any, clock: Any, run_dir: Any, launch_plan: Any, consent: bool, clear: bool) -> Any:
        asked.append((consent, clear))
        return FakeDriver(load_app_model(NOTES), FakeClock())

    monkeypatch.setattr(replay_mod, "resolve_launch", plan)
    monkeypatch.setattr(replay_mod, "_windows_driver", driver)
    monkeypatch.setattr(replay_mod, "SystemClock", FakeClock)
    command = ["replay", str(original.root), "--until", fid, "--out", str(tmp_path / "r")]
    refused = runner.invoke(app, command)
    assert refused.exit_code == 3
    assert "--allow-unisolated" in refused.output
    assert asked == []  # onaysız sürücü kurulmaz

    done = runner.invoke(app, [*command, "--allow-unisolated"])
    assert f"{fid}: 1/1 denemede yeniden üretildi" in done.output, done.output
    assert asked == [(NOTES, "Notlar.exe"), (True, False)]
    [again] = [p for p in (tmp_path / "r").iterdir() if p.is_dir()]
    assert json.loads(RunDir(again).manifest_path.read_text(encoding="utf-8"))["app_id"] == "Notlar.exe"


def test_unisolated_flag_is_refused_for_other_platforms(tmp_path: Path) -> None:
    original = _run(NOTES, tmp_path / "orig")
    result = runner.invoke(app, ["replay", str(original.root), "--allow-unisolated"])
    assert result.exit_code == 3
    assert "yalnızca Windows" in result.output


def test_reported_replay_command_carries_windows_consent(tmp_path: Path) -> None:
    original = _run(NOTES, tmp_path / "orig")
    assert "--allow-unisolated" not in _crash(original)["repro"]["replay_command"]
    text = original.events_path.read_text(encoding="utf-8")
    assert text.count('"platform":"fake","mode"') == 1
    original.events_path.write_text(
        text.replace('"platform":"fake","mode"', '"platform":"windows","mode"'), encoding="utf-8"
    )
    commands = [f.repro.replay_command for f in build_report(original).findings if f.repro is not None]
    assert commands
    assert all(c.endswith(" --allow-unisolated") for c in commands)
