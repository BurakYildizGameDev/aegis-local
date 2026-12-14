from __future__ import annotations

import pytest

from aegis.core.clock import FakeClock
from aegis.core.config import RunConfig
from aegis.engine.budget import Budget, build_phase_plan
from aegis.engine.state_machine import IllegalTransition, RunState, StateMachine


def cfg(**run: object) -> RunConfig:
    return RunConfig.model_validate({"run": {"duration_s": 100, **run}})


# ---------------------------------------------------------------- durum makinesi
def test_happy_path_and_recover_resume() -> None:
    sm = StateMachine()
    for state in (RunState.PREFLIGHT, RunState.SETUP, RunState.LAUNCH, RunState.EXPLORE, RunState.FUZZ):
        sm.go(state)
    assert sm.go(RunState.RECOVER) is RunState.FUZZ
    assert sm.resume_phase is RunState.FUZZ
    sm.go(RunState.FUZZ)
    for state in (RunState.TEARDOWN, RunState.REPORT, RunState.DONE):
        sm.go(state)
    assert sm.finished
    assert sm.history[0] is RunState.INIT


@pytest.mark.parametrize(
    ("path", "bad"),
    [
        ((), RunState.EXPLORE),  # INIT → EXPLORE
        ((RunState.PREFLIGHT,), RunState.LAUNCH),  # SETUP atlanamaz
        ((RunState.PREFLIGHT, RunState.SETUP, RunState.LAUNCH, RunState.EXPLORE), RunState.EXPLORE),
        ((RunState.PREFLIGHT, RunState.ABORTED), RunState.EXPLORE),
        ((RunState.PREFLIGHT, RunState.SETUP, RunState.LAUNCH, RunState.TEARDOWN), RunState.EXPLORE),
    ],
)
def test_illegal_transitions(path: tuple[RunState, ...], bad: RunState) -> None:
    sm = StateMachine()
    for state in path:
        sm.go(state)
    assert not sm.can(bad)
    with pytest.raises(IllegalTransition, match=bad.value):
        sm.go(bad)


def test_teardown_reachable_from_everywhere_except_terminal() -> None:
    for state in RunState:
        if state in {RunState.TEARDOWN, RunState.REPORT, RunState.DONE}:
            continue
        assert RunState.TEARDOWN in StateMachine.allowed(state), state


# ---------------------------------------------------------------- faz planı
def test_auto_plan_drops_net_chaos_without_network() -> None:
    plan = build_phase_plan(cfg())
    assert [s.phase for s in plan] == [RunState.EXPLORE, RunState.FUZZ, RunState.STRESS]
    assert sum(s.duration_s for s in plan) == pytest.approx(100)
    assert plan[0].duration_s == pytest.approx(100 * 0.40 / 0.90)


def test_plan_with_network_and_explicit_phases() -> None:
    def plan(network: dict[str, object]) -> list[RunState]:
        config = RunConfig.model_validate({"run": {"duration_s": 100}, "network": network})
        return [s.phase for s in build_phase_plan(config)]

    assert plan({"enabled": True, "chaos": {"enabled": True}})[-1] is RunState.NET_CHAOS
    assert RunState.NET_CHAOS not in plan({"enabled": True})  # yalnızca yakalama: kaosa süre ayrılmaz
    explicit = build_phase_plan(cfg(phases=["stress", "explore"]))
    assert [s.phase for s in explicit] == [RunState.EXPLORE, RunState.STRESS]  # sıra sabit
    zero = build_phase_plan(
        cfg(phases=["stress"], phase_ratios={"explore": 1.0, "fuzz": 0.0, "stress": 0.0, "net_chaos": 0.0})
    )
    assert [(s.phase, s.duration_s) for s in zero] == [(RunState.STRESS, 100.0)]
    none_left = build_phase_plan(
        cfg(phase_ratios={"explore": 0.0, "fuzz": 0.0, "stress": 0.0, "net_chaos": 1.0})
    )
    assert [(s.phase, s.duration_s) for s in none_left] == [(RunState.EXPLORE, 100.0)]


@pytest.mark.parametrize(
    ("duration", "chaos", "expected"),
    [(300, {}, 60), (120, {}, 24), (1200, {}, 120), (300, {"min_duration_s": 0}, 30)],
)
def test_short_runs_get_a_useful_chaos_phase(duration: int, chaos: dict[str, float], expected: float) -> None:
    config = RunConfig.model_validate(
        {"run": {"duration_s": duration}, "network": {"enabled": True, "chaos": {"enabled": True, **chaos}}}
    )
    slots = {slot.phase: slot.duration_s for slot in build_phase_plan(config)}
    assert slots[RunState.NET_CHAOS] == pytest.approx(expected)
    assert sum(slots.values()) == pytest.approx(duration)
    assert slots[RunState.EXPLORE] / slots[RunState.FUZZ] == pytest.approx(0.40 / 0.35)  # oranlar korunur


# ---------------------------------------------------------------- bütçe
def test_budget_phases_advance_with_clock() -> None:
    clock = FakeClock()
    budget = Budget(cfg(phase_ratios={"explore": 0.5, "fuzz": 0.5, "stress": 0.0, "net_chaos": 0.0}), clock)
    assert budget.advance_phase() is RunState.EXPLORE
    clock.advance(49)
    assert budget.phase_remaining() == pytest.approx(1)
    clock.advance(2)
    assert budget.advance_phase() is RunState.FUZZ
    assert budget.remaining_s == pytest.approx(49)
    clock.advance(60)
    assert budget.advance_phase() is None
    assert budget.exhausted
    assert budget.phase_remaining() == 0.0


def test_budget_limits() -> None:
    config = RunConfig.model_validate(
        {"run": {"max_recoveries": 2, "max_findings": 1}, "explore": {"max_actions_per_screen": 2}}
    )
    budget = Budget(config, FakeClock())
    assert budget.allow_action("s1")
    budget.record_action("s1")
    budget.record_action("s1")
    assert not budget.allow_action("s1")
    assert budget.allow_action("s2")
    assert budget.actions_done == 2
    assert budget.record_recovery()
    assert budget.record_recovery()
    assert not budget.record_recovery()
    budget.reset_recoveries()
    assert budget.consecutive_recoveries == 0
    assert budget.allow_new_finding()
    budget.record_finding()
    assert not budget.allow_new_finding()
