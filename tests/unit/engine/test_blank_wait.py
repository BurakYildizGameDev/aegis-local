"""İçeriksiz ekranda döndürmek yerine içerik beklenir (ADR 0074)."""

from __future__ import annotations

import random

from aegis.core.models import Action, ActionType, Capability, ScreenState
from aegis.engine.screen_graph import ScreenGraph
from aegis.engine.strategies.unvisited_first import BLANK_WAIT_LIMIT, UnvisitedFirst

from .test_exit_loops import Budget
from .test_trap_exit import screen

CAPS = frozenset({Capability.ROTATE, Capability.BACK})


def blank(name: str = "s1:blank") -> ScreenState:
    return screen().model_copy(update={"screen_hash": name})


def choose(strategy: UnvisitedFirst, seen: ScreenState) -> Action:
    graph = ScreenGraph()
    graph.observe(seen.screen_hash)
    action = strategy.next_action(seen, graph, random.Random(1), Budget())
    assert action is not None
    return action


def test_blank_screen_is_given_time_before_it_is_restarted() -> None:
    strategy = UnvisitedFirst(CAPS)
    kinds = [choose(strategy, blank()).type for _ in range(BLANK_WAIT_LIMIT + 2)]
    assert kinds[:BLANK_WAIT_LIMIT] == [ActionType.WAIT] * BLANK_WAIT_LIMIT
    assert ActionType.WAIT not in kinds[BLANK_WAIT_LIMIT:]


def test_a_wait_that_worked_does_not_use_up_the_limit() -> None:
    strategy = UnvisitedFirst(CAPS)
    for _ in range(BLANK_WAIT_LIMIT * 2):
        assert choose(strategy, blank()).type is ActionType.WAIT
        assert choose(strategy, screen("save")).type is not ActionType.WAIT


def test_screen_with_text_or_of_another_app_is_not_waited_on() -> None:
    shown = screen("title")
    label = shown.elements[0].model_copy(update={"clickable": False, "text": "Kulaklık takılı değil"})
    assert choose(UnvisitedFirst(CAPS), shown.model_copy(update={"elements": [label]})).type is not (
        ActionType.WAIT
    )
    other = blank().model_copy(update={"is_target_app": False})
    assert choose(UnvisitedFirst(CAPS), other).type is not ActionType.WAIT
