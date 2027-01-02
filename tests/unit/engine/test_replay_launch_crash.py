"""ADR 0103: uygulama açılırken görülen çökme ve çökme döngüsünün yeniden oynatılması ve küçültülmesi.

`aegis run --platform fake` ile üretilen gerçek bir koşuda `repro.action_ids`'i boş olan açılış çökmesi
ve çökme döngüsü bulgularının `replay` ve `minimize` ile doğrulanması.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import yaml
from typer.testing import CliRunner

from aegis.cli.app import app
from aegis.core.events import EventReader, RunEvent
from aegis.core.rundir import RunDir
from aegis.oracles.crash import ON_LAUNCH

runner = CliRunner()
WIDER_NOTE = "hata daha önce kaydedilen veriye bağlı olabilir"


def _launch_crash_model() -> dict[str, Any]:
    return {
        "app_id": "com.aegis.fake.launchcrash",
        "start": "home",
        "screens": {
            "home": {
                "window": ".MainActivity",
                "elements": [
                    {
                        "id": "corrupt",
                        "type": "button",
                        "text": "Bozuk kaydet...",
                        "sets_flag": "corrupt",
                    },
                    {"id": "trigger_restart", "type": "button", "text": "Yeniden baslat"},
                ],
            },
        },
        "bugs": [
            {
                "id": "TAP_CRASH",
                "when": {"screen": "home", "tap": "trigger_restart"},
                "then": "crash_managed",
                "exception": "java.lang.NumberFormatException",
                "message": "bad tap",
            },
            {
                "id": "LAUNCH_CRASH",
                "when": {"screen": "home", "launch": True, "flag": "corrupt"},
                "then": "crash_managed",
                "exception": "java.lang.IllegalStateException",
                "message": "corrupt prefs",
            },
        ],
    }


def _corrupt_action_id(events: list[RunEvent], before_seq: int) -> str:
    for event in events:
        if event.seq >= before_seq:
            break
        if event.kind != "action_planned":
            continue
        action = event.data.get("action") or {}
        target = action.get("target") or {}
        if target.get("resource_id") == "corrupt":
            return str(action["action_id"])
    raise AssertionError("corrupt aksiyonu açılış çökmesinden önce bulunamadı")


def _run_launch_crash(tmp_path: Path) -> tuple[RunDir, dict[str, Any], dict[str, Any], str]:
    """Sahte uygulamada gerçek bir koşu yapar; açılış çökmesi ve çökme döngüsü bulgularını döndürür."""
    model_path = tmp_path / "launch_crash.yaml"
    model_path.write_text(yaml.safe_dump(_launch_crash_model(), allow_unicode=True), encoding="utf-8")
    orig_out = tmp_path / "orig"
    run_res = runner.invoke(
        app,
        [
            "run",
            "--platform",
            "fake",
            "--artifact",
            str(model_path),
            "--duration",
            "15",
            "--seed",
            "1",
            "--out",
            str(orig_out),
            "--fail-on",
            "none",
        ],
    )
    assert run_res.exit_code == 0, run_res.output
    [orig_root] = [p for p in orig_out.iterdir() if p.is_dir()]
    orig = RunDir(orig_root)

    findings: list[dict[str, Any]] = json.loads(orig.findings_path.read_text(encoding="utf-8"))
    empty_repro = [f for f in findings if f.get("repro") is not None and f["repro"]["action_ids"] == []]
    assert len(empty_repro) == 2

    launch_crash = next(
        f
        for f in empty_repro
        if f["rule_id"] == ON_LAUNCH and not str(f["title"]).startswith("Çökme döngüsü")
    )
    crash_loop = next(
        f for f in empty_repro if f["rule_id"] == ON_LAUNCH and str(f["title"]).startswith("Çökme döngüsü")
    )
    assert launch_crash["fingerprint"] != crash_loop["fingerprint"]

    events = list(EventReader(orig.events_path))
    loop_events = [e for e in events if e.kind == "recovery" and e.data.get("step") == "crash_loop_detected"]
    assert loop_events
    assert crash_loop["first_seen_seq"] == loop_events[0].seq

    corrupt_id = _corrupt_action_id(events, int(launch_crash["first_seen_seq"]))
    return orig, launch_crash, crash_loop, corrupt_id


def test_replay_launch_crash_uses_since_wipe_directly(tmp_path: Path) -> None:
    orig, launch_crash, _, _ = _run_launch_crash(tmp_path)
    fid = str(launch_crash["finding_id"])
    rep_out = tmp_path / "rep_launch"

    rep = runner.invoke(
        app,
        ["replay", str(orig.root), "--until", fid, "--attempts", "2", "--out", str(rep_out)],
    )
    assert rep.exit_code == 0, rep.output
    lines = [line for line in rep.output.splitlines() if line.strip()]
    assert lines
    assert any(WIDER_NOTE in line for line in lines[:3]), rep.output
    note_pos = rep.output.index(WIDER_NOTE)
    assert "deneme" not in rep.output[:note_pos]
    attempt_lines = [line for line in lines if line.startswith("deneme ")]
    assert len(attempt_lines) == 2
    assert sum(1 for p in rep_out.iterdir() if p.is_dir()) == 2
    assert f"{fid}: 2/2 denemede yeniden üretildi" in rep.output


def test_replay_crash_loop_reproduces_from_since_wipe(tmp_path: Path) -> None:
    orig, _, crash_loop, _ = _run_launch_crash(tmp_path)
    fid = str(crash_loop["finding_id"])
    rep_out = tmp_path / "rep_loop"

    rep = runner.invoke(
        app,
        ["replay", str(orig.root), "--until", fid, "--out", str(rep_out)],
    )
    assert rep.exit_code == 0, rep.output
    lines = [line for line in rep.output.splitlines() if line.strip()]
    assert lines
    assert any(WIDER_NOTE in line for line in lines[:3]), rep.output
    assert "deneme" not in rep.output[: rep.output.index(WIDER_NOTE)]
    attempt_lines = [line for line in lines if line.startswith("deneme ")]
    assert len(attempt_lines) == 1
    assert sum(1 for p in rep_out.iterdir() if p.is_dir()) == 1
    assert f"{fid}: 1/1 denemede yeniden üretildi" in rep.output


def test_minimize_launch_crash_shrinks_to_single_corrupt_step(tmp_path: Path) -> None:
    orig, launch_crash, _, corrupt_id = _run_launch_crash(tmp_path)
    fid = str(launch_crash["finding_id"])

    mini = runner.invoke(
        app,
        ["minimize", str(orig.root), "--finding", fid, "--out", str(tmp_path / "min")],
    )
    assert mini.exit_code == 0, mini.output
    assert WIDER_NOTE in mini.output
    updated_findings: list[dict[str, Any]] = json.loads(orig.findings_path.read_text(encoding="utf-8"))
    updated = next(f for f in updated_findings if f["finding_id"] == fid)
    assert updated["repro"]["minimized"] is True
    assert updated["repro"]["action_ids"] == [corrupt_id]
    assert len(updated["repro"]["action_ids"]) == 1
