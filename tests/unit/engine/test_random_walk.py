from __future__ import annotations

import random
from collections import Counter

import pytest

from aegis.core.models import ActionType, Capability, ScreenState
from aegis.engine.strategies.random_walk import RandomWalk
from aegis.engine.strategies.registry import STRATEGIES

from ..core.factories import ELEMENT, SCREEN


class _Budget:
    remaining_s = 10.0
    actions_done = 0


class _Graph:
    def visit_count(self, screen_hash: str) -> int:
        return 0

    def tried_count(self, screen_hash: str, element_id: str) -> int:
        return 0


ALL = frozenset(Capability)


def test_distribution_and_determinism() -> None:
    walk = RandomWalk(ALL)
    rng = random.Random(1)
    kinds = Counter(walk.next_action(SCREEN, _Graph(), rng, _Budget()).type for _ in range(2000))  # type: ignore[union-attr]
    assert kinds[ActionType.BACK] / 2000 == pytest.approx(0.05, abs=0.02)
    assert kinds[ActionType.ROTATE] / 2000 == pytest.approx(0.05, abs=0.02)
    assert kinds[ActionType.TAP] > 1600
    a = [walk.next_action(SCREEN, _Graph(), random.Random(9), _Budget()) for _ in range(3)]
    assert a[0] == a[1] == a[2]


def test_capabilities_respected() -> None:
    walk = RandomWalk(frozenset({Capability.TAP}))
    rng = random.Random(3)
    assert {walk.next_action(SCREEN, _Graph(), rng, _Budget()).type for _ in range(300)} == {ActionType.TAP}  # type: ignore[union-attr]


def test_inputs_and_empty_screen() -> None:
    field = ELEMENT.model_copy(update={"clickable": False, "editable": True})
    screen = SCREEN.model_copy(update={"elements": (field,)})
    walk = RandomWalk(ALL, back_p=0, rotate_p=0)
    action = walk.next_action(screen, _Graph(), random.Random(1), _Budget())
    assert action is not None
    assert action.type is ActionType.INPUT_TEXT
    assert action.payload is not None
    assert action.target == field.locator
    no_input = RandomWalk(frozenset({Capability.TAP}), back_p=0, rotate_p=0)
    assert no_input.next_action(screen, _Graph(), random.Random(1), _Budget()) is None
    empty: ScreenState = SCREEN.model_copy(update={"elements": ()})
    assert walk.next_action(empty, _Graph(), random.Random(1), _Budget()) is None


def test_registry() -> None:
    assert "random_walk" in STRATEGIES
    assert isinstance(STRATEGIES.get("random_walk")(ALL), RandomWalk)
