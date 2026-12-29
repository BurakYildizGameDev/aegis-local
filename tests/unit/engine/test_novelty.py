"""Denenmemiş adaylar arasında hiç görülmemiş öğe önce gelir (ADR 0083)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from aegis.core.models import Action, ActionType, Bounds, Capability, Locator
from aegis.drivers.fake.app_model import FakeAppModel
from aegis.engine.strategies.candidates import Candidate
from aegis.engine.strategies.novelty import ROWS_TRIED, Novelty
from aegis.engine.strategies.unvisited_first import UnvisitedFirst

from .helpers import config, run_fake

STATES = 5
SHARED = 10


def _tap(name: str | None, path: str, text: str | None = None) -> Candidate:
    target = Locator(
        resource_id=name,
        text=text,
        class_name="Button",
        structural_path=path,
        bounds=Bounds(x1=0, y1=0, x2=10, y2=10),
    )
    return Candidate(Action(action_id="", type=ActionType.TAP, target=target, origin="explorer"), path)


def test_element_tried_in_another_state_waits_for_a_new_one() -> None:
    novelty = Novelty()
    menu, new = _tap("menu", "0/1"), _tap("new", "0/2")
    novelty.note("s1", "Main", menu.action)
    assert novelty.freshest("s2", "Main", [menu, new]) == [new]
    assert novelty.freshest("s2", "Main", [menu]) == [menu]  # atlanmaz, yalnız sona kalır
    assert novelty.freshest("s3", "Other", [menu, new]) == [menu, new]  # başka pencerede başka öğedir


def test_long_list_gives_way_after_a_few_rows() -> None:
    novelty = Novelty()
    rows = [_tap(None, f"0/3/{i}", f"Satır {i}") for i in range(8)]
    button = _tap(None, "0/4/0", "Ayarlar")
    for row in rows[: ROWS_TRIED - 1]:
        novelty.note("s1", "Main", row.action)
    assert rows[-1] in novelty.freshest("s1", "Main", [rows[-1], button])
    novelty.note("s1", "Main", rows[ROWS_TRIED - 1].action)
    assert novelty.freshest("s1", "Main", [rows[-1], button]) == [button]


def test_rotation_is_new_once_per_window() -> None:
    novelty = Novelty()
    rotate = Candidate(Action(action_id="", type=ActionType.ROTATE, origin="explorer"), "rotate")
    button = _tap("new", "0/2")
    assert novelty.freshest("s1", "Main", [rotate, button]) == [rotate, button]
    novelty.note("s1", "Main", rotate.action)
    assert novelty.freshest("s2", "Main", [rotate, button]) == [button]
    assert novelty.freshest("s2", "Main", [rotate]) == [rotate]  # atlanmaz, yalnız sona kalır
    assert novelty.freshest("s3", "Other", [rotate, button]) == [rotate, button]


def test_other_actions_are_not_reordered() -> None:
    novelty = Novelty()
    back = Candidate(Action(action_id="", type=ActionType.BACK, origin="explorer"), "back")
    novelty.note("s1", "Main", back.action)
    assert novelty.freshest("s1", "Main", [back, _tap("new", "0/2")])[0] == back


def _app() -> dict[str, Any]:
    """Aynı pencerenin her hali aynı düğmeleri ve sonrakine götüren yeni bir düğmeyi taşır."""
    screens: dict[str, Any] = {}
    for i in range(STATES):
        elements = [{"id": f"ortak{n}", "type": "button", "text": f"Düğme {n}"} for n in range(SHARED)]
        if i < STATES - 1:
            elements.append({"id": f"ileri{i}", "type": "button", "text": f"İleri {i}", "goto": f"h{i + 1}"})
        screens[f"h{i}"] = {"window": "Main", "elements": elements}
    return {"app_id": "com.fake.states", "start": "h0", "screens": screens}


@pytest.mark.parametrize("seed", [1, 2, 3, 4, 5])
def test_states_behind_new_buttons_are_reached_before_known_buttons_repeat(tmp_path: Path, seed: int) -> None:
    _, events, _ = run_fake(
        tmp_path,
        FakeAppModel.model_validate(_app()),
        seed=seed,
        cfg=config(duration_s=60),
        strategy=UnvisitedFirst(frozenset({Capability.BACK})),
    )
    taps = 0
    seen: set[str] = set()
    for event in events:
        if event.kind == "screen_observed":
            seen.add(event.data["screen_hash"])
            if len(seen) == STATES:
                break
        taps += event.kind == "action_planned"
    assert len(seen) == STATES
    assert taps <= SHARED + 2 * STATES, taps
