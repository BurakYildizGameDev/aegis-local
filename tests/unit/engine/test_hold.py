"""Dokunulabilen öğe basılı da tutulur: menü, seçim ve düzenleme çoğu zaman böyle açılır (ADR 0085)."""

from __future__ import annotations

import random
from typing import Any

from aegis.core.models import (
    Action,
    ActionType,
    Bounds,
    Capability,
    ElementType,
    Locator,
    ScreenState,
    UIElement,
)
from aegis.engine.screen_graph import ScreenGraph
from aegis.engine.strategies.novelty import HOLDS, Novelty
from aegis.engine.strategies.unvisited_first import UnvisitedFirst

CAPS = frozenset({Capability.LONG_PRESS, Capability.BACK})


def _element(path: str, name: str | None = None, text: str = "", **flags: Any) -> UIElement:
    bounds = Bounds(x1=0, y1=0, x2=10, y2=10)
    return UIElement(
        element_id=f"{path}{name}",
        element_type=ElementType.BUTTON,
        locator=Locator(resource_id=name, text=text, class_name="View", structural_path=path, bounds=bounds),
        bounds=bounds,
        text=text,
        **{"clickable": True, "long_clickable": True, **flags},
    )


def _screen(*elements: UIElement, window: str = "Main") -> ScreenState:
    return ScreenState(
        screen_hash=f"s1:{window}",
        abstraction_level=1,
        foreground_app="com.fake",
        window_name=window,
        is_target_app=True,
        elements=elements,
        captured_at=0.0,
    )


def _run(screen: ScreenState, turns: int, caps: frozenset[Capability] = CAPS) -> list[Action]:
    strategy, graph, rng = UnvisitedFirst(caps), ScreenGraph(), random.Random(1)
    out: list[Action] = []
    for _ in range(turns):
        action = strategy.next_action(screen, graph, rng, None)  # type: ignore[arg-type]
        assert action is not None
        graph.record(screen.screen_hash, action, screen.screen_hash)
        out.append(action)
    return out


def test_every_element_is_tapped_first_and_then_held_once() -> None:
    taken = _run(_screen(_element("0/1", "a"), _element("0/2", "b", long_clickable=False)), 12)
    kinds = [a.type for a in taken]
    assert kinds[:3] == [ActionType.TAP, ActionType.TAP, ActionType.LONG_PRESS]
    assert kinds.count(ActionType.LONG_PRESS) == 1
    assert taken[2].target is not None
    assert taken[2].target.resource_id == "a"


def test_dangerous_elements_and_missing_capability_are_respected() -> None:
    disabled = _element("0/1", "a", enabled=False)
    assert ActionType.LONG_PRESS not in [
        a.type for a in _run(_screen(disabled, _element("0/2", "b", long_clickable=False)), 6)
    ]
    only_back = frozenset({Capability.BACK})
    assert ActionType.LONG_PRESS not in [a.type for a in _run(_screen(_element("0/1", "a")), 6, only_back)]


def test_list_rows_are_one_kind_and_each_window_has_its_own_share() -> None:
    novelty = Novelty()
    rows = [_element(f"0/3/{i}", text=f"Satır {i}") for i in range(6)]
    assert novelty.hold("Main", rows) is not None
    assert novelty.hold("Main", rows) is None
    assert novelty.hold("Other", rows) is not None
    many = [_element(f"0/{i}", f"id{i}") for i in range(HOLDS + 4)]
    assert sum(novelty.hold("Third", many) is not None for _ in many) == HOLDS
