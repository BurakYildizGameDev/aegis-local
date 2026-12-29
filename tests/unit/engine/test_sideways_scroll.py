"""Yana kayan sayfalar: aşağı kaydırma işe yaramayınca yana denenir (ADR 0074)."""

from __future__ import annotations

import random

import pytest

from aegis.core.models import ActionType, Capability, ScreenState
from aegis.engine.screen_graph import ScreenGraph
from aegis.engine.strategies.candidates import ActionPolicy, Candidate, build_candidates, with_sideways

from .test_trap_exit import screen


def pager(class_name: str) -> ScreenState:
    shown = screen("page")
    element = shown.elements[0]
    locator = element.locator.model_copy(update={"class_name": class_name})
    element = element.model_copy(update={"clickable": False, "scrollable": True, "locator": locator})
    return shown.model_copy(update={"elements": (element,)})


def scrolls(seen: ScreenState, graph: ScreenGraph) -> list[Candidate]:
    found = build_candidates(seen, frozenset({Capability.SCROLL}), ActionPolicy(), random.Random(1))
    return [c for c in with_sideways("s1:a", found, graph) if c.action.type is ActionType.SCROLL]


def directions(candidates: list[Candidate]) -> list[str]:
    return [c.action.params["direction"] for c in candidates]


def test_sideways_is_offered_only_after_down_changed_nothing() -> None:
    seen, graph = pager("android.view.View"), ScreenGraph()
    (down,) = scrolls(seen, graph)
    assert down.action.params["direction"] == "down"

    graph.record("s1:a", down.action, "s1:a")
    both = scrolls(seen, graph)
    assert directions(both) == ["down", "right"]
    assert graph.tried_count("s1:a", both[1].signature) == 0  # aşağı kaydırmadan ayrı sayılır

    graph.mark_changed("s1:a", down.action)
    assert directions(scrolls(seen, graph)) == ["down"]


@pytest.mark.parametrize(
    "class_name", ["androidx.viewpager.widget.ViewPager", "android.widget.HorizontalScrollView"]
)
def test_known_pagers_go_sideways_at_once(class_name: str) -> None:
    assert directions(scrolls(pager(class_name), ScreenGraph())) == ["right"]
