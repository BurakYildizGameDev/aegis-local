"""Uygulamadan tekrar tekrar çıkaran aksiyon başka seçenek varken seçilmez (ADR 0070)."""

from __future__ import annotations

import random

import pytest

from aegis.core.models import Action, Capability, ScreenState
from aegis.engine.screen_graph import ScreenGraph, action_signature
from aegis.engine.strategies.base import MAX_EXITS, ExplorationStrategy, keeps_leaving
from aegis.engine.strategies.candidates import ActionPolicy, trap_exit
from aegis.engine.strategies.coordinate_grid import CoordinateGrid
from aegis.engine.strategies.unvisited_first import UnvisitedFirst

from .test_trap_exit import screen, tap

HERE = "s1:a"
BROWSER = "s1:chrome"
CAPS: frozenset[Capability] = frozenset()


class Budget:
    remaining_s = 100.0
    actions_done = 0


def graph_with(exits: int, inside: int = 0, others: int = 9) -> ScreenGraph:
    """`source` düğmesi `exits` kez tarayıcıyı açtı, `inside` kez uygulamada kaldı; `save` hep kaldı."""
    graph = ScreenGraph()
    graph.observe(HERE)
    graph.observe(BROWSER, is_target_app=False)
    for _ in range(exits):
        graph.record(HERE, tap("source", 0), BROWSER)
    for _ in range(inside):
        graph.record(HERE, tap("source", 0), HERE)
    for _ in range(others):
        graph.record(HERE, tap("save", 1), HERE)
    return graph


def picked(strategy: ExplorationStrategy, graph: ScreenGraph, seen: ScreenState) -> set[str]:
    def name(action: Action | None) -> str:
        return str(action.target.resource_id) if action and action.target else "-"

    return {name(strategy.next_action(seen, graph, random.Random(s), Budget())) for s in range(30)}


def test_action_keeps_leaving_after_two_exits_that_outnumber_the_rest() -> None:
    signature = action_signature(tap("source", 0))
    assert not keeps_leaving(graph_with(MAX_EXITS - 1), HERE, signature)
    assert keeps_leaving(graph_with(MAX_EXITS), HERE, signature)
    assert not keeps_leaving(graph_with(MAX_EXITS, inside=2), HERE, signature)
    assert not keeps_leaving(graph_with(MAX_EXITS), HERE, action_signature(tap("save", 1)))


@pytest.mark.parametrize("make", [UnvisitedFirst, CoordinateGrid])
def test_button_that_opens_the_browser_is_dropped_while_others_remain(
    make: type[UnvisitedFirst] | type[CoordinateGrid],
) -> None:
    both = screen("source", "save")

    def chosen(exits: int) -> set[str]:
        graph = graph_with(exits)
        for cell in CoordinateGrid(CAPS).actions():
            for _ in range(9):
                graph.record(HERE, cell, HERE)
        return picked(make(CAPS), graph, both)

    assert chosen(MAX_EXITS - 1) == {"source"}  # en az denenen o
    assert "source" not in chosen(MAX_EXITS)


def test_only_choice_is_still_used() -> None:
    assert picked(UnvisitedFirst(CAPS), graph_with(MAX_EXITS), screen("source")) == {"source"}


def test_trap_exit_drops_it_too() -> None:
    def names(*ids: str) -> set[str | None]:
        actions = (
            trap_exit(screen(*ids), graph_with(MAX_EXITS), CAPS, ActionPolicy(), random.Random(s))
            for s in range(30)
        )
        return {a.target.resource_id for a in actions if a and a.target}

    assert names("source", "save") == {"save"}
    assert names("source") == {"source"}
