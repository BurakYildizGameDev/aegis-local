"""Tuş basışı (ActionType.KEY) aksiyonlarının gezinme yolu sayılmadığını doğrulayan testler."""

from __future__ import annotations

import pytest

from aegis.core.models import Action, ActionType, Bounds, Locator
from aegis.engine.screen_graph import ScreenGraph, action_signature


def _key_action(action_id: str = "A000001") -> Action:
    return Action(
        action_id=action_id,
        type=ActionType.KEY,
        params={"key": "dpad_left"},
        origin="explorer",
    )


def _tap_action(action_id: str = "A000002") -> Action:
    return Action(
        action_id=action_id,
        type=ActionType.TAP,
        target=Locator(
            resource_id="com.example:id/next",
            class_name="android.widget.Button",
            structural_path="0/1",
            bounds=Bounds(x1=0, y1=0, x2=100, y2=50),
        ),
        origin="explorer",
    )


def _back_action(action_id: str = "A000003") -> Action:
    return Action(action_id=action_id, type=ActionType.BACK, origin="explorer")


def test_key_only_transition_returns_no_path_and_increments_tried() -> None:
    graph = ScreenGraph()
    graph.observe("A")
    graph.observe("B")
    key = _key_action()
    sig = action_signature(key)

    assert graph.tried_count("A", sig) == 0
    graph.record("A", key, "B")

    assert graph.path_to("B", "A") is None
    assert graph.tried_count("A", sig) == 1


@pytest.mark.parametrize(
    ("include_key", "nav_action"),
    [
        pytest.param(True, _tap_action(), id="key_and_tap"),
        pytest.param(True, _back_action(), id="key_and_back"),
        pytest.param(False, _tap_action(), id="tap_only"),
    ],
)
def test_path_uses_navigating_action_and_excludes_key(include_key: bool, nav_action: Action) -> None:
    graph = ScreenGraph()
    graph.observe("A")
    graph.observe("B")
    if include_key:
        graph.record("A", _key_action("A000001"), "B")
        graph.record("A", _key_action("A000004"), "B")
    graph.record("A", nav_action, "B")

    path = graph.path_to("B", "A")
    assert path is not None
    assert path == [nav_action]
    assert all(step.type is not ActionType.KEY for step in path)
