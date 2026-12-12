"""A10: replay — betik çıkarma (origin süzgeci, kısaltılmış payload'ın yeniden üretimi, canary'ler),
REPLAY fazında yeniden üretme, strict/tolerant sapma ve determinizm (fake sürücü)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from aegis.core.clock import FakeClock
from aegis.core.errors import ConfigError
from aegis.core.events import RunEvent
from aegis.drivers.fake.driver import FakeDriver
from aegis.engine.replay import ReplayMode, ReplayPlan, ReplayScript, load_script
from aegis.engine.strategies.unvisited_first import UnvisitedFirst

from .helpers import run_fake
from .test_a7_scenarios import LIBRARY, PRIVACY, _cfg, _oracles, _rules  # noqa: F401  (autouse fixture)


def _original(tmp_path: Path, seed: int = 3) -> tuple[Path, Any, list[RunEvent]]:
    run_dir = tmp_path / "orig"
    run_dir.mkdir()
    cfg = _cfg()
    caps = FakeDriver(PRIVACY, FakeClock()).capabilities()
    result, events, _ = run_fake(
        run_dir,
        PRIVACY,
        seed=seed,
        cfg=cfg,
        strategy=UnvisitedFirst(caps, cfg.explore),
        oracles=_oracles(),
        payloads=LIBRARY,
    )
    return run_dir, result, events


def _replay(
    tmp_path: Path, script: ReplayScript, name: str = "rep", **plan: Any
) -> tuple[Any, list[RunEvent]]:
    run_dir = tmp_path / name
    run_dir.mkdir()
    cfg = _cfg()
    caps = FakeDriver(PRIVACY, FakeClock()).capabilities()
    result, events, _ = run_fake(
        run_dir,
        PRIVACY,
        seed=script.master_seed,
        cfg=cfg,
        strategy=UnvisitedFirst(caps, cfg.explore),
        oracles=_oracles(),
        payloads=LIBRARY,
        replay=ReplayPlan(script=script, run_id="orig", **plan),
    )
    return result, events


def _crash(result: Any) -> Any:
    return next(f for f in result.findings if f.rule_id == "STAB-CRASH-001")


def test_script_keeps_test_actions_and_regenerates_truncated_payload(tmp_path: Path) -> None:
    run_dir, result, events = _original(tmp_path)
    crash = _crash(result)
    script = load_script(run_dir, crash.finding_id, payloads=LIBRARY)
    assert script.target is not None
    assert script.target.fingerprint == crash.fingerprint
    assert script.steps
    origins = {s.action.origin for s in script.steps}
    assert origins <= {"explorer", "fuzzer", "stress"}  # setup_flow / recovery alınmaz
    assert set(script.action_ids) <= set(crash.repro.action_ids)
    long_inputs = [s.action for s in script.steps if s.action.payload and len(s.action.payload) > 5000]
    assert long_inputs, "T01'i tetikleyen uzun başlık geri üretilmeli"
    assert all("payload_truncated" not in a.params for a in long_inputs)
    logged = {e.data["action"]["action_id"]: e.data["action"] for e in events if e.kind == "action_planned"}
    assert all(logged[a.action_id]["params"].get("payload_truncated") for a in long_inputs)
    with pytest.raises(ConfigError):
        load_script(run_dir, "F-9999", payloads=LIBRARY)


def test_replay_reproduces_crash_and_records_replay_phase(tmp_path: Path) -> None:
    run_dir, result, _ = _original(tmp_path)
    crash = _crash(result)
    script = load_script(run_dir, crash.finding_id, payloads=LIBRARY)
    replayed, events = _replay(tmp_path, script)
    assert replayed.reason == "replay_reproduced"
    assert crash.fingerprint in {f.fingerprint for f in replayed.findings}
    assert any(e.kind == "phase_changed" and e.data["to"] == "replay" for e in events)
    performed = [e.data["action"] for e in events if e.kind == "action_planned"]
    replayed_actions = [a for a in performed if a["origin"] == "replay"]
    assert replayed_actions
    assert {a["params"]["replay_of"] for a in replayed_actions} <= set(script.action_ids)
    assert any(a["origin"] == "setup_flow" for a in performed)  # giriş flow'u yeniden çalıştı
    summary = next(e for e in events if e.kind == "run_finished").data["replay"]
    assert summary["reproduced"] is True
    assert summary["target"]["fingerprint"] == crash.fingerprint
    assert summary["of_run"] == "orig"
    assert replayed.replay == summary


def test_replay_is_deterministic(tmp_path: Path) -> None:
    run_dir, result, _ = _original(tmp_path)
    script = load_script(run_dir, _crash(result).finding_id, payloads=LIBRARY)
    _replay(tmp_path, script, "a")
    _replay(tmp_path, script, "b")
    assert (tmp_path / "a" / "events.jsonl").read_bytes() == (tmp_path / "b" / "events.jsonl").read_bytes()


def test_strict_stops_at_first_divergence_tolerant_continues(tmp_path: Path) -> None:
    run_dir, result, _ = _original(tmp_path)
    script = load_script(run_dir, _crash(result).finding_id, payloads=LIBRARY)
    first = script.steps[0]
    broken = ReplayScript(
        source=script.source,
        master_seed=script.master_seed,
        steps=(
            type(first)(
                action=first.action.model_copy(update={"screen_hash_before": "s:yok"}),
                expect_target=first.expect_target,
            ),
            *script.steps[1:],
        ),
        target=script.target,
        canaries=script.canaries,
    )
    strict, strict_events = _replay(tmp_path, broken, "strict", mode=ReplayMode.STRICT)
    assert strict.reason == "replay_diverged"
    divergence = next(e.data for e in strict_events if e.data.get("name") == "replay_divergence")
    assert (divergence["step"], divergence["expected"]) == (1, "s:yok")
    assert strict.replay["performed"] == 0
    tolerant, _ = _replay(tmp_path, broken, "tolerant", mode=ReplayMode.TOLERANT)
    assert tolerant.reason == "replay_reproduced"
    assert tolerant.replay["divergences"] >= 1
    assert tolerant.replay["first_divergence"]["replay_of"] == first.action.action_id


def test_full_replay_without_target_runs_whole_script(tmp_path: Path) -> None:
    run_dir, result, _ = _original(tmp_path)
    script = load_script(run_dir, payloads=LIBRARY)
    assert script.target is None
    assert len(script.steps) > len(load_script(run_dir, _crash(result).finding_id, payloads=LIBRARY).steps)
    assert script.canaries  # fuzz canary'leri aynı değerlerle izlenir
    replayed, _ = _replay(tmp_path, script, "full")
    assert replayed.reason in {"replay_complete", "max_recoveries"}
    assert replayed.replay["reproduced"] is None
