"""A10 çekirdek sözleşmeler: koşu sonrası olay (`finding_minimized`) ekleme ve bitmişlik, canary'nin aynı
değerle izlemeye alınması, REPLAY fazı geçişleri."""

from __future__ import annotations

from pathlib import Path

import pytest

from aegis.core.clock import FakeClock
from aegis.core.events import EventLogError, EventReader, EventWriter, append_annotation
from aegis.core.rundir import RunDir
from aegis.engine.canary import CanaryFactory, CanaryRegistry, canary_namespace
from aegis.engine.state_machine import RunState, StateMachine


def _finished_run(tmp_path: Path, finish: bool = True) -> RunDir:
    clock = FakeClock()
    with EventWriter(tmp_path / "events.jsonl", clock) as writer:
        writer.write("run_started", {"master_seed": 1})
        clock.advance(3.5)
        if finish:
            writer.write("run_finished", {"reason": "budget_exhausted"})
    return RunDir(tmp_path)


def test_post_run_annotation_keeps_run_finished(tmp_path: Path) -> None:
    run = _finished_run(tmp_path)
    event = append_annotation(run.events_path, "finding_minimized", {"finding_id": "F-0001"})
    assert (event.seq, event.ts) == (3, 3.5)  # sıra devam eder, duvar saati yok
    append_annotation(run.events_path, "finding_minimized", {"finding_id": "F-0002"})
    kinds = [e.kind for e in EventReader(run.events_path)]
    assert kinds == ["run_started", "run_finished", "finding_minimized", "finding_minimized"]
    assert run.is_finished()
    with pytest.raises(ValueError, match="koşu sonrası"):
        append_annotation(run.events_path, "finding", {})


def test_annotation_refused_on_unfinished_run(tmp_path: Path) -> None:
    run = _finished_run(tmp_path, finish=False)
    with pytest.raises(EventLogError):
        append_annotation(run.events_path, "finding_minimized", {"finding_id": "F-0001"})
    assert not run.is_finished()


def test_adopt_registers_same_value_without_advancing_factory() -> None:
    original = CanaryRegistry(CanaryFactory(canary_namespace(7)))
    value = original.issue("email")
    replay = CanaryRegistry(CanaryFactory(canary_namespace(7)))
    assert replay.adopt(value, "email", payload_id="email.valid")
    assert not replay.adopt(value, "email")  # zaten izleniyor
    assert not replay.adopt("AGC-bozuk-0001-zz", "free_text")  # CRC tutmuyor
    assert replay.values() == (value,)
    assert replay.factory.issued == 0
    info = replay.info(value)
    assert info is not None
    assert (info.kind, info.payload_id) == ("email", "email.valid")
    assert [h.canary for h in replay.find(f"x {value} y")] == [value]


def test_replay_is_a_test_phase() -> None:
    sm = StateMachine()
    for state in (RunState.PREFLIGHT, RunState.SETUP, RunState.LAUNCH, RunState.SETUP_FLOWS, RunState.REPLAY):
        sm.go(state)
    sm.go(RunState.RECOVER)
    assert sm.resume_phase is RunState.REPLAY
    sm.go(RunState.REPLAY)
    sm.go(RunState.TEARDOWN)
