"""Deneyecek şeyi kalmayan faz erken biter, süresi sonrakilere geçer (ADR 0082)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from aegis.core.clock import FakeClock
from aegis.core.events import RunEvent
from aegis.core.models import Action, ActionType, Bounds, Locator
from aegis.engine.budget import Budget
from aegis.engine.idle_watch import IDLE_S, MIN_ACTIONS, IdleWatch
from aegis.engine.orchestrator import Orchestrator
from aegis.engine.state_machine import RunState

from .helpers import config, run_fake

ONE_SCREEN: dict[str, Any] = {
    "app_id": "com.x",
    "start": "main",
    "screens": {"main": {"window": "com.x.Main", "elements": [{"id": "a"}, {"id": "b"}]}},
}


def _phases(events: list[RunEvent]) -> dict[str, float]:
    """Faz → ilk başladığı an."""
    out: dict[str, float] = {}
    for event in events:
        if event.kind == "phase_changed":
            out.setdefault(event.data["to"], event.ts)
    return out


def _handed(events: list[RunEvent]) -> list[str]:
    return [e.data["phase"] for e in events if e.data.get("name") == "phase_exhausted"]


def test_single_screen_app_spends_the_idle_time_on_stress(tmp_path: Path) -> None:
    _, events, _ = run_fake(tmp_path, ONE_SCREEN, cfg=config(duration_s=600))
    assert _handed(events) == ["explore", "fuzz"]
    started = _phases(events)
    assert started["fuzz"] - started["explore"] < 100  # oranla 267 sn sürerdi
    assert started["teardown"] - started["stress"] > 350  # oranla 133 sn sürerdi
    assert started["teardown"] - started["explore"] == pytest.approx(600, abs=15)  # koşu kısalmaz


def test_app_with_new_screens_keeps_its_exploration_time(tmp_path: Path) -> None:
    screens = {
        f"s{i}": {"window": f"com.x.S{i}", "elements": [{"id": f"b{i}", "goto": f"s{(i + 1) % 400}"}]}
        for i in range(400)
    }
    model = {"app_id": "com.x", "start": "s0", "screens": screens}
    _, events, _ = run_fake(tmp_path, model, cfg=config(duration_s=300))
    assert "explore" not in _handed(events)


def test_running_leak_probe_is_not_cut(tmp_path: Path) -> None:
    def wire(orch: Orchestrator) -> None:
        orch.leaks.suspect = "com.x.Baska"
        orch.leaks.abort = lambda: None  # type: ignore[method-assign]
        orch.leaks.next_action = lambda *_: None  # type: ignore[method-assign]

    _, events, _ = run_fake(tmp_path, ONE_SCREEN, cfg=config(duration_s=600), on_orchestrator=wire)
    assert _handed(events) == []


def _tap(element: str, origin: Any = "explorer") -> Action:
    bounds = Bounds(x1=0, y1=0, x2=10, y2=10)
    target = Locator(class_name="B", resource_id=element, structural_path=element, bounds=bounds)
    return Action(action_id="", type=ActionType.TAP, target=target, origin=origin)


@pytest.mark.parametrize(
    ("last", "exhausted"),
    [
        (_tap("a"), True),
        (_tap("yeni"), False),
        (_tap("a", "fuzzer"), False),  # aynı alana yeni yük
    ],
)
def test_repeating_known_actions_is_idle(last: Action, exhausted: bool) -> None:
    watch = IdleWatch()
    watch.on_screen("s", 0.0)
    for _ in range(MIN_ACTIONS + 1):
        watch.on_action("s", _tap("a"), 0.0)
    assert not watch.exhausted(IDLE_S - 1, 200.0)
    watch.on_action("s", last, IDLE_S)
    assert watch.exhausted(IDLE_S, 200.0) is exhausted
    assert not watch.exhausted(IDLE_S, 7200.0)  # uzun fazda eşik de uzundur


def test_few_slow_actions_are_not_idle() -> None:
    watch = IdleWatch()
    watch.on_screen("s", 0.0)
    for _ in range(3):
        watch.on_action("s", _tap("a"), 0.0)
    assert not watch.exhausted(300.0, 200.0)


def test_hand_over_keeps_the_total_and_the_ratios() -> None:
    clock = FakeClock()
    budget = Budget(config(duration_s=900), clock)
    fuzz, stress = budget.plan[1].duration_s, budget.plan[2].duration_s
    clock.advance(100)
    assert budget.hand_over() == pytest.approx(budget.total_s - 100 - fuzz - stress)
    assert budget.advance_phase() is RunState.FUZZ
    assert budget.plan[1].duration_s + budget.plan[2].duration_s == pytest.approx(800)
    assert budget.plan[1].duration_s / budget.plan[2].duration_s == pytest.approx(fuzz / stress)


def test_last_phase_hands_nothing_over() -> None:
    budget = Budget(config(duration_s=100, phases=["explore"]), FakeClock())
    assert budget.hand_over() == 0.0
    assert budget.phase_remaining() == pytest.approx(100)
