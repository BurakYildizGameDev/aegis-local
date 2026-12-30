"""Ekranını kendi çizen uygulama: ağaçta dokunulacak öğe yoksa ızgarayla dokunulur (ADR 0090)."""

from __future__ import annotations

import random

from aegis.core.models import Action, ActionType, Capability, ScreenState
from aegis.engine.screen_graph import ScreenGraph
from aegis.engine.strategies.coordinate_grid import GRID_CLASS
from aegis.engine.strategies.unvisited_first import UnvisitedFirst

from .test_hold import _element, _screen

CAPS = frozenset({Capability.TAP, Capability.LONG_PRESS, Capability.ROTATE, Capability.BACK})
CELLS = 32


def _play(screen: ScreenState, turns: int) -> list[Action]:
    strategy, graph, rng = UnvisitedFirst(CAPS), ScreenGraph(), random.Random(1)
    graph.observe(screen.screen_hash, window_name=screen.window_name, foreground_app=screen.foreground_app)
    out = []
    for _ in range(turns):
        action = strategy.next_action(screen, graph, rng, None)  # type: ignore[arg-type]
        assert action is not None
        graph.record(screen.screen_hash, action, screen.screen_hash)
        out.append(action)
    return out


def _grid(actions: list[Action]) -> list[Action]:
    return [a for a in actions if a.target is not None and a.target.class_name == GRID_CLASS]


def test_drawn_game_is_tapped() -> None:
    """Ölçüldü (iskambil oyunu): 293 keşif aksiyonunun 182'si aynı öğeyi basılı tutmaktı, hiç dokunulmadı."""
    board = _screen(_element("0/1", "board", clickable=False))
    taken = _play(board, 120)
    assert len(_grid(taken)) > 60
    assert {a.type for a in taken[:4]} & {ActionType.ROTATE, ActionType.LONG_PRESS}  # bilinenler önce


def test_empty_screen_between_others_gets_one_round() -> None:
    """Ölçüldü (Tape Measure): boş ara ekrana 476 kez dokunuldu, görülen ekran 24'ten 5'e düştü."""
    blank = _screen(_element("0/1", "blank", clickable=False, long_clickable=False))
    strategy, graph, rng = UnvisitedFirst(CAPS), ScreenGraph(), random.Random(1)
    taken = []
    for name in (blank.screen_hash, "home"):
        graph.observe(name, window_name=blank.window_name, foreground_app=blank.foreground_app)
    for _ in range(200):
        action = strategy.next_action(blank, graph, rng, None)  # type: ignore[arg-type]
        assert action is not None
        rotated = action.type is ActionType.ROTATE
        graph.record(blank.screen_hash, action, "home" if rotated else blank.screen_hash)
        taken.append(action)
    assert 0 < len(_grid(taken)) <= CELLS


def test_page_with_text_gets_one_round() -> None:
    page = _screen(_element("0/1", "about", text="Sürüm 1.0", clickable=False, long_clickable=False))
    assert 0 < len(_grid(_play(page, 200))) <= CELLS


def test_screen_with_a_button_is_not_tapped_blindly() -> None:
    assert _grid(_play(_screen(_element("0/1", "ok")), 60)) == []


def test_other_apps_are_not_tapped_blindly() -> None:
    other = _screen(_element("0/1", "x", clickable=False)).model_copy(update={"is_target_app": False})
    assert _grid(_play(other, 60)) == []
