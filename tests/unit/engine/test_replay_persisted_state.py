"""ADR 0103: kalıcı duruma bağlı bulguların yeniden oynatılması ve küçültülmesi.

`load_script` (`since_wipe`, `relaunch`, hedef içi `recovery` BACK, `relaunch_at_end`),
`ReplayScript.subset`, orkestratörün `REPLAY` fazı (`relaunch`, `same_screen_only`,
`relaunch_at_end`) ve CLI `replay`/`minimize` geri dönüş davranışını doğrular.
"""

from __future__ import annotations

import json
import shutil
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
import yaml
from typer.testing import CliRunner

from aegis.cli.app import app
from aegis.core.clock import FakeClock
from aegis.core.events import EventReader, EventWriter, RunEvent
from aegis.core.models import Action, ActionOrigin, ActionType, Bounds, Locator
from aegis.core.rundir import RunDir
from aegis.engine.replay import (
    ReplayMode,
    ReplayPlan,
    ReplayScript,
    ReplayStep,
    ReplayTarget,
    load_script,
)

from .helpers import run_fake

runner = CliRunner()


def _locator(resource_id: str) -> Locator:
    return Locator(
        resource_id=resource_id,
        class_name="fake.Button",
        structural_path="0/0",
        bounds=Bounds(x1=0, y1=0, x2=100, y2=100),
    )


def _action(
    action_id: str,
    *,
    action_type: ActionType = ActionType.TAP,
    origin: ActionOrigin = "explorer",
    screen_hash: str | None = "s:home",
    resource_id: str | None = None,
) -> Action:
    return Action(
        action_id=action_id,
        type=action_type,
        target=_locator(resource_id) if resource_id is not None else None,
        origin=origin,
        screen_hash_before=screen_hash,
    )


def _write_action(writer: EventWriter, action: Action) -> int:
    return writer.write("action_planned", {"action": action.model_dump(mode="json", exclude_none=True)})


def _write_recovery(writer: EventWriter, step: str, reason: str = "app_died") -> int:
    return writer.write("recovery", {"reason": reason, "step": step, "consecutive": 1})


def _write_finding(
    writer: EventWriter,
    finding_id: str,
    repro_action_ids: list[str] | None,
    *,
    fingerprint: str = "fp-0001",
    first_seen_seq: int = 1,
) -> int:
    repro: dict[str, Any] | None = None if repro_action_ids is None else {"action_ids": repro_action_ids}
    return writer.write(
        "finding",
        {
            "new": True,
            "finding": {
                "finding_id": finding_id,
                "fingerprint": fingerprint,
                "rule_id": "STAB-CRASH-001",
                "title": "Test çökmesi",
                "first_seen_seq": first_seen_seq,
                "repro": repro,
            },
        },
    )


def _screen_hash(events: list[RunEvent], window_name: str) -> str:
    return next(
        str(e.data["screen_hash"])
        for e in events
        if e.kind == "screen_observed" and e.data.get("window_name") == window_name
    )


# ------------------------------------------------------------------ 1-5: load_script & subset
@pytest.mark.parametrize("wipe_step", ["clear_data", "reinstall", "snapshot"])
def test_since_wipe_takes_actions_after_last_wipe(tmp_path: Path, wipe_step: str) -> None:
    with EventWriter(tmp_path / "events.jsonl", FakeClock()) as writer:
        writer.write("run_started", {"master_seed": 7})
        writer.write("screen_observed", {"screen_hash": "s:home", "is_target_app": True})
        _write_action(writer, _action("A000001"))
        _write_recovery(writer, "clear_data", reason="crash_loop")
        _write_action(writer, _action("A000002"))
        _write_recovery(writer, wipe_step, reason="crash_loop")
        _write_action(writer, _action("A000003"))
        _write_recovery(writer, "restart", reason="ui_stuck")
        _write_action(writer, _action("A000004"))
        _write_recovery(writer, "launch", reason="app_died")
        seq = _write_action(writer, _action("A000005"))
        _write_finding(writer, "F-0001", ["A000005"], first_seen_seq=seq)
        _write_recovery(writer, "clear_data", reason="crash_loop")
        _write_action(writer, _action("A000006"))

    short = load_script(tmp_path, "F-0001")
    wide = load_script(tmp_path, "F-0001", since_wipe=True)

    assert short.action_ids == ("A000005",)
    assert wide.action_ids == ("A000003", "A000004", "A000005")


@pytest.mark.parametrize("step", ["restart", "launch"])
def test_relaunch_marks_next_played_step_across_setup_flow(tmp_path: Path, step: str) -> None:
    with EventWriter(tmp_path / "events.jsonl", FakeClock()) as writer:
        writer.write("run_started", {"master_seed": 7})
        writer.write("screen_observed", {"screen_hash": "s:home", "is_target_app": True})
        _write_recovery(writer, step)
        _write_action(writer, _action("A000001"))
        _write_recovery(writer, step)
        _write_action(writer, _action("A000002", origin="setup_flow"))
        _write_action(writer, _action("A000003"))
        seq = _write_action(writer, _action("A000004"))
        _write_finding(writer, "F-0001", ["A000003", "A000004"], first_seen_seq=seq)

    wide = load_script(tmp_path, "F-0001", since_wipe=True)
    short = load_script(tmp_path, "F-0001")

    assert wide.action_ids == ("A000001", "A000003", "A000004")
    assert [s.relaunch for s in wide.steps] == [False, True, False]
    assert short.action_ids == ("A000003", "A000004")
    assert [s.relaunch for s in short.steps] == [False, False]


def test_recovery_back_kept_only_on_target_screen_and_foreground_dropped(tmp_path: Path) -> None:
    with EventWriter(tmp_path / "events.jsonl", FakeClock()) as writer:
        writer.write("run_started", {"master_seed": 7})
        writer.write("screen_observed", {"screen_hash": "s:app", "is_target_app": True})
        _write_action(writer, _action("A000001", screen_hash="s:app"))
        _write_action(
            writer,
            _action("A000002", action_type=ActionType.BACK, origin="recovery", screen_hash="s:app"),
        )
        _write_action(
            writer,
            _action("A000003", action_type=ActionType.FOREGROUND, origin="recovery", screen_hash="s:app"),
        )
        writer.write("screen_observed", {"screen_hash": "s:other", "is_target_app": False})
        _write_action(
            writer,
            _action("A000004", action_type=ActionType.BACK, origin="recovery", screen_hash="s:other"),
        )
        _write_action(
            writer,
            _action("A000005", action_type=ActionType.FOREGROUND, origin="recovery", screen_hash="s:other"),
        )
        writer.write("screen_observed", {"screen_hash": "s:app", "is_target_app": True})
        _write_action(writer, _action("A000006", screen_hash="s:app"))

    script = load_script(tmp_path)

    assert script.action_ids == ("A000001", "A000002", "A000006")
    assert [s.same_screen_only for s in script.steps] == [False, True, False]
    assert script.steps[1].action.type is ActionType.BACK


def test_subset_propagates_relaunch_and_preserves_same_screen_only(tmp_path: Path) -> None:
    script = ReplayScript(
        source=tmp_path,
        master_seed=7,
        steps=(
            ReplayStep(action=_action("A000001"), relaunch=False, same_screen_only=False),
            ReplayStep(action=_action("A000002"), relaunch=True, same_screen_only=False),
            ReplayStep(
                action=_action("A000003", action_type=ActionType.BACK, origin="recovery"),
                relaunch=False,
                same_screen_only=True,
            ),
            ReplayStep(action=_action("A000004"), relaunch=False, same_screen_only=False),
        ),
    )

    dropped_middle = script.subset(["A000001", "A000003", "A000004"])
    dropped_prefix = script.subset(["A000003", "A000004"])
    starts_at_relaunch = script.subset(["A000002", "A000004"])

    assert dropped_middle.action_ids == ("A000001", "A000003", "A000004")
    assert [s.relaunch for s in dropped_middle.steps] == [False, True, False]
    assert [s.same_screen_only for s in dropped_middle.steps] == [False, True, False]
    assert [s.relaunch for s in dropped_prefix.steps] == [False, False]
    assert [s.same_screen_only for s in dropped_prefix.steps] == [True, False]
    assert [s.relaunch for s in starts_at_relaunch.steps] == [False, False]


def test_relaunch_at_end_reflects_repro_action_ids_and_none(tmp_path: Path) -> None:
    with EventWriter(tmp_path / "events.jsonl", FakeClock()) as writer:
        writer.write("run_started", {"master_seed": 7})
        writer.write("screen_observed", {"screen_hash": "s:home", "is_target_app": True})
        seq = _write_action(writer, _action("A000001"))
        _write_finding(writer, "F-0001", [], fingerprint="fp-1", first_seen_seq=seq)
        _write_finding(writer, "F-0002", ["A000001"], fingerprint="fp-2", first_seen_seq=seq)
        _write_finding(writer, "F-0003", None, fingerprint="fp-3", first_seen_seq=seq)

    empty_short = load_script(tmp_path, "F-0001")
    empty_wide = load_script(tmp_path, "F-0001", since_wipe=True)
    nonempty = load_script(tmp_path, "F-0002")
    none_short = load_script(tmp_path, "F-0003")
    none_wide = load_script(tmp_path, "F-0003", since_wipe=True)

    assert empty_short.relaunch_at_end is True
    assert empty_short.steps == ()
    assert empty_wide.relaunch_at_end is True
    assert empty_wide.action_ids == ("A000001",)
    assert nonempty.relaunch_at_end is False
    assert nonempty.action_ids == ("A000001",)
    assert none_short.relaunch_at_end is False
    assert none_short.steps == ()
    assert none_wide.relaunch_at_end is False
    assert none_wide.steps == ()


# ------------------------------------------------------------------ 6-8: Orkestratör
def test_orchestrator_replays_persisted_flag_across_relaunch(tmp_path: Path) -> None:
    model: dict[str, Any] = {
        "app_id": "com.aegis.fake.persist",
        "start": "home",
        "screens": {
            "home": {
                "window": ".HomeActivity",
                "elements": [
                    {"id": "open_settings", "type": "button", "text": "Ayarlar", "goto": "settings"},
                    {"id": "trigger", "type": "button", "text": "Tetikle"},
                ],
            },
            "settings": {
                "window": ".SettingsActivity",
                "elements": [
                    {"id": "enable_flag", "type": "button", "text": "Bayrak Ac", "sets_flag": "beta"},
                ],
            },
        },
        "bugs": [
            {
                "id": "P01",
                "when": {"screen": "home", "tap": "trigger", "flag": "beta"},
                "then": "crash_managed",
                "exception": "java.lang.IllegalStateException",
                "message": "beta crashed",
            }
        ],
    }
    probe_script = ReplayScript(
        source=tmp_path,
        master_seed=1,
        steps=(
            ReplayStep(action=_action("A000001", screen_hash=None, resource_id="open_settings")),
            ReplayStep(action=_action("A000002", screen_hash=None, resource_id="enable_flag")),
            ReplayStep(
                action=_action("A000003", screen_hash=None, resource_id="trigger"),
                relaunch=True,
            ),
        ),
    )
    probe_res, probe_events, _ = run_fake(
        tmp_path, model, name="probe.jsonl", replay=ReplayPlan(script=probe_script, grace_s=1.0)
    )
    assert probe_res.findings
    finding = probe_res.findings[0]
    home_hash = _screen_hash(probe_events, ".HomeActivity")
    settings_hash = _screen_hash(probe_events, ".SettingsActivity")
    assert home_hash != settings_hash

    full_script = ReplayScript(
        source=tmp_path,
        master_seed=1,
        steps=(
            ReplayStep(action=_action("A000001", screen_hash=home_hash, resource_id="open_settings")),
            ReplayStep(action=_action("A000002", screen_hash=settings_hash, resource_id="enable_flag")),
            ReplayStep(
                action=_action("A000003", screen_hash=home_hash, resource_id="trigger"),
                relaunch=True,
            ),
        ),
        target=ReplayTarget(
            finding_id=finding.finding_id,
            fingerprint=finding.fingerprint,
            rule_id=finding.rule_id,
            title=finding.title,
        ),
    )
    full_res, full_events, _ = run_fake(
        tmp_path,
        model,
        name="full.jsonl",
        replay=ReplayPlan(script=full_script, mode=ReplayMode.STRICT, grace_s=1.0),
    )
    assert full_res.reason == "replay_reproduced"
    assert full_res.replay is not None
    assert full_res.replay["reproduced"] is True
    assert full_res.replay["divergences"] == 0
    planned = {
        e.data["action"]["params"]["replay_of"]: e.data["action"]["screen_hash_before"]
        for e in full_events
        if e.kind == "action_planned" and e.data["action"].get("origin") == "replay"
    }
    assert planned["A000002"] == settings_hash
    assert planned["A000003"] == home_hash

    short_script = full_script.subset(["A000003"])
    short_res, _, _ = run_fake(
        tmp_path,
        model,
        name="short.jsonl",
        replay=ReplayPlan(script=short_script, mode=ReplayMode.STRICT, grace_s=1.0),
    )
    assert short_res.reason == "replay_complete"
    assert short_res.replay is not None
    assert short_res.replay["reproduced"] is False


def test_orchestrator_same_screen_only_skips_on_mismatch_and_runs_back_on_match(tmp_path: Path) -> None:
    model: dict[str, Any] = {
        "app_id": "com.aegis.fake.backonly",
        "start": "home",
        "screens": {
            "home": {
                "window": ".HomeActivity",
                "elements": [
                    {"id": "open_detail", "type": "button", "text": "Detay", "goto": "detail"},
                ],
            },
            "detail": {
                "window": ".DetailActivity",
                "elements": [
                    {"id": "stay", "type": "button", "text": "Kal"},
                ],
            },
        },
        "bugs": [],
    }
    probe_script = ReplayScript(
        source=tmp_path,
        master_seed=1,
        steps=(ReplayStep(action=_action("A000001", screen_hash=None, resource_id="open_detail")),),
    )
    _, probe_events, _ = run_fake(
        tmp_path, model, name="probe.jsonl", replay=ReplayPlan(script=probe_script, grace_s=1.0)
    )
    home_hash = _screen_hash(probe_events, ".HomeActivity")
    detail_hash = _screen_hash(probe_events, ".DetailActivity")

    mismatch_script = ReplayScript(
        source=tmp_path,
        master_seed=1,
        steps=(
            ReplayStep(action=_action("A000001", screen_hash=home_hash, resource_id="open_detail")),
            ReplayStep(
                action=_action(
                    "A000002", action_type=ActionType.BACK, origin="recovery", screen_hash=home_hash
                ),
                same_screen_only=True,
            ),
        ),
    )
    mismatch_res, mismatch_events, _ = run_fake(
        tmp_path,
        model,
        name="mismatch.jsonl",
        replay=ReplayPlan(script=mismatch_script, mode=ReplayMode.STRICT, grace_s=1.0),
    )
    assert mismatch_res.reason == "replay_complete"
    assert mismatch_res.replay is not None
    assert mismatch_res.replay["divergences"] == 0
    assert not any(e.data.get("name") == "replay_divergence" for e in mismatch_events)
    assert not any(
        e.kind == "action_planned" and e.data["action"].get("type") == "back" for e in mismatch_events
    )
    mismatch_screens = [e.data["screen_hash"] for e in mismatch_events if e.kind == "screen_observed"]
    assert mismatch_screens[-1] == detail_hash

    match_script = ReplayScript(
        source=tmp_path,
        master_seed=1,
        steps=(
            ReplayStep(action=_action("A000001", screen_hash=home_hash, resource_id="open_detail")),
            ReplayStep(
                action=_action(
                    "A000002", action_type=ActionType.BACK, origin="recovery", screen_hash=detail_hash
                ),
                same_screen_only=True,
            ),
        ),
    )
    match_res, match_events, _ = run_fake(
        tmp_path,
        model,
        name="match.jsonl",
        replay=ReplayPlan(script=match_script, mode=ReplayMode.STRICT, grace_s=1.0),
    )
    assert match_res.reason == "replay_complete"
    assert match_res.replay is not None
    assert match_res.replay["divergences"] == 0
    assert any(
        e.kind == "action_planned"
        and e.data["action"].get("type") == "back"
        and e.data["action"].get("params", {}).get("replay_of") == "A000002"
        for e in match_events
    )
    match_screens = [e.data["screen_hash"] for e in match_events if e.kind == "screen_observed"]
    assert match_screens[-1] == home_hash


def test_orchestrator_relaunch_at_end_reproduces_launch_crash(tmp_path: Path) -> None:
    model: dict[str, Any] = {
        "app_id": "com.aegis.fake.launchcrash",
        "start": "home",
        "screens": {
            "home": {
                "window": ".HomeActivity",
                "elements": [
                    {"id": "corrupt", "type": "button", "text": "Boz", "sets_flag": "corrupt_state"},
                ],
            },
        },
        "bugs": [
            {
                "id": "L01",
                "when": {"screen": "home", "launch": True, "flag": "corrupt_state"},
                "then": "crash_managed",
                "exception": "java.lang.IllegalStateException",
                "message": "corrupt on launch",
            }
        ],
    }
    probe_script = ReplayScript(
        source=tmp_path,
        master_seed=1,
        steps=(ReplayStep(action=_action("A000001", screen_hash=None, resource_id="corrupt")),),
        relaunch_at_end=True,
    )
    probe_res, _, _ = run_fake(
        tmp_path, model, name="probe.jsonl", replay=ReplayPlan(script=probe_script, grace_s=1.0)
    )
    assert probe_res.findings
    finding = probe_res.findings[0]
    target = ReplayTarget(
        finding_id=finding.finding_id,
        fingerprint=finding.fingerprint,
        rule_id=finding.rule_id,
        title=finding.title,
    )

    with_relaunch = replace(probe_script, target=target, relaunch_at_end=True)
    repro_res, _, _ = run_fake(
        tmp_path, model, name="repro.jsonl", replay=ReplayPlan(script=with_relaunch, grace_s=1.0)
    )
    assert repro_res.reason == "replay_reproduced"
    assert repro_res.replay is not None
    assert repro_res.replay["reproduced"] is True

    without_relaunch = replace(probe_script, target=target, relaunch_at_end=False)
    plain_res, _, _ = run_fake(
        tmp_path, model, name="plain.jsonl", replay=ReplayPlan(script=without_relaunch, grace_s=1.0)
    )
    assert plain_res.reason == "replay_complete"
    assert plain_res.replay is not None
    assert plain_res.replay["reproduced"] is False


# ------------------------------------------------------------------ 9: CLI
def _shrink_finding_repro_to_last(events_path: Path, finding_id: str) -> tuple[str, str]:
    """Bulgunun repro.action_ids listesini son aksiyona indirir; (ayar_id, son_id) döndürür."""
    enable_id: str | None = None
    last_id: str | None = None
    updated_lines: list[str] = []
    for raw_line in events_path.read_text(encoding="utf-8").splitlines():
        if not raw_line.strip():
            continue
        obj: dict[str, Any] = json.loads(raw_line)
        data = obj.get("data") or {}
        if obj.get("kind") == "action_planned" and last_id is None:
            action = data.get("action") or {}
            target = action.get("target") or {}
            if target.get("resource_id") == "enable_flag":
                enable_id = str(action["action_id"])
        if obj.get("kind") == "finding" and data.get("new"):
            finding = data.get("finding") or {}
            if finding.get("finding_id") == finding_id:
                action_ids = list((finding.get("repro") or {}).get("action_ids") or ())
                assert len(action_ids) >= 2
                last_id = str(action_ids[-1])
                finding["repro"]["action_ids"] = [last_id]
        updated_lines.append(json.dumps(obj, ensure_ascii=False))
    assert enable_id is not None
    assert last_id is not None
    events_path.write_text("\n".join(updated_lines) + "\n", encoding="utf-8")
    return enable_id, last_id


def test_cli_replay_and_minimize_fall_back_to_since_wipe(tmp_path: Path) -> None:
    model: dict[str, Any] = {
        "app_id": "com.aegis.fake.persistcli",
        "start": "home",
        "screens": {
            "home": {
                "window": ".HomeActivity",
                "elements": [
                    {"id": "open_settings", "type": "button", "text": "Ayarlar...", "goto": "settings"},
                    {"id": "trigger", "type": "button", "text": "Tetikle"},
                ],
            },
            "settings": {
                "window": ".SettingsActivity",
                "elements": [
                    {
                        "id": "enable_flag",
                        "type": "button",
                        "text": "Bayrak Ac...",
                        "sets_flag": "beta",
                        "goto": "home",
                    },
                ],
            },
        },
        "bugs": [
            {
                "id": "P01",
                "when": {"screen": "home", "tap": "trigger", "flag": "beta"},
                "then": "crash_managed",
                "exception": "java.lang.IllegalStateException",
                "message": "beta crashed",
            }
        ],
    }
    model_path = tmp_path / "persist.yaml"
    model_path.write_text(yaml.safe_dump(model, allow_unicode=True), encoding="utf-8")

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
    crash = next(f for f in findings if f["rule_id"] == "STAB-CRASH-001")
    fid = str(crash["finding_id"])

    enable_id, trigger_id = _shrink_finding_repro_to_last(orig.events_path, fid)
    assert list(EventReader(orig.events_path))  # yazılan JSONL geçerli

    orig_budget_root = tmp_path / "orig_budget"
    shutil.copytree(orig.root, orig_budget_root)

    note = "hata daha önce kaydedilen veriye bağlı olabilir"
    rep = runner.invoke(
        app,
        ["replay", str(orig.root), "--until", fid, "--attempts", "2", "--out", str(tmp_path / "rep")],
    )
    assert rep.exit_code == 0, rep.output
    assert note in rep.output
    note_pos = rep.output.index(note)
    before_note = rep.output[:note_pos]
    after_note = rep.output[note_pos:]
    assert before_note.count("yeniden üretildi: hayır") == 2
    assert after_note.count("yeniden üretildi: evet") == 2
    assert f"{fid}: 2/2 denemede yeniden üretildi" in after_note

    no_reset = runner.invoke(
        app,
        [
            "replay",
            str(orig.root),
            "--until",
            fid,
            "--attempts",
            "2",
            "--reset",
            "none",
            "--out",
            str(tmp_path / "rep_none"),
        ],
    )
    assert no_reset.exit_code == 1, no_reset.output
    assert note not in no_reset.output
    assert "deneme 3/4:" not in no_reset.output
    assert f"{fid}: 0/2 denemede yeniden üretildi" in no_reset.output

    mini = runner.invoke(
        app,
        ["minimize", str(orig.root), "--finding", fid, "--out", str(tmp_path / "min_full")],
    )
    assert mini.exit_code == 0, mini.output
    assert note in mini.output
    updated_findings: list[dict[str, Any]] = json.loads(orig.findings_path.read_text(encoding="utf-8"))
    updated = next(f for f in updated_findings if f["finding_id"] == fid)
    assert updated["repro"]["minimized"] is True
    assert enable_id in updated["repro"]["action_ids"]
    assert trigger_id in updated["repro"]["action_ids"]

    budget = runner.invoke(
        app,
        [
            "minimize",
            str(orig_budget_root),
            "--finding",
            fid,
            "--max-attempts",
            "3",
            "--out",
            str(tmp_path / "min_budget"),
        ],
    )
    assert budget.exit_code == 0, budget.output
    assert note in budget.output
    assert "bütçe bitti" in budget.output
    [min_dir] = [p for p in (tmp_path / "min_budget").iterdir() if p.is_dir()]
    record: dict[str, Any] = json.loads((min_dir / "minimize.json").read_text(encoding="utf-8"))
    assert record["reproduced"] is True
    assert record["complete"] is False
    assert record["attempts"] == 3
    assert len(record["log"]) == 3
    assert len(list(min_dir.glob("attempt_*"))) == 3
