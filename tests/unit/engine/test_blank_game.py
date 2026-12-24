"""Uçtan uca (sahte sürücü): çizimi arka plandan dönünce kaybolan oyun (UX-BLANK-001, ADR 0057)."""

from __future__ import annotations

import random
from pathlib import Path
from typing import Any

import pytest
from PIL import Image, ImageDraw

from aegis.core.config import RunConfig
from aegis.core.models import Action, ActionResult, ActionType, ScreenState
from aegis.drivers.fake.driver import FakeDriver
from aegis.engine.strategies.base import BudgetView, ExplorationStrategy, ScreenGraphView
from aegis.oracles.blank_screen import BlankScreenOracle

from .helpers import run_fake
from .test_a6_scenarios import GATE


class _Script(ExplorationStrategy):
    """Üçüncü sırada arka plana alır, sonra bekler gibi dokunur."""

    name = "script"

    def __init__(self) -> None:
        self.count = 0

    def next_action(
        self, screen: ScreenState, graph: ScreenGraphView, rng: random.Random, budget: BudgetView
    ) -> Action:
        self.count += 1
        kind = ActionType.BACKGROUND if self.count == 3 else ActionType.WAIT
        return Action(action_id="", type=kind, params={"ms": 1500, "duration_ms": 500}, origin="explorer")

    def on_result(self, action: Action, result: ActionResult, new_screen: ScreenState) -> None:
        return None


@pytest.mark.parametrize("loses_surface", [True, False])
def test_game_that_stays_black_after_resume(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, loses_surface: bool
) -> None:
    lost = False
    real_screen, real_perform = FakeDriver.get_screen, FakeDriver.perform

    def get_screen(self: FakeDriver) -> ScreenState:
        return real_screen(self).model_copy(update={"tree_available": False, "elements": ()})

    def perform(self: FakeDriver, action: Action) -> ActionResult:
        nonlocal lost
        lost = lost or (loses_surface and action.type is ActionType.BACKGROUND)
        return real_perform(self, action)

    def capture(self: FakeDriver, dest: Path) -> Path:
        dest.parent.mkdir(parents=True, exist_ok=True)
        image = Image.new("RGB", (270, 600), (0, 0, 0))
        if not lost:
            ImageDraw.Draw(image).rectangle((60, 200, 200, 260), fill=(250, 200, 40))
        image.save(dest)
        return dest

    monkeypatch.setattr(FakeDriver, "get_screen", get_screen)
    monkeypatch.setattr(FakeDriver, "perform", perform)
    monkeypatch.setattr(FakeDriver, "capture_screenshot", capture)
    cfg: Any = RunConfig.model_validate({"run": {"duration_s": 60, "settle_ms": 100}})

    def shots(orchestrator: Any) -> None:
        orchestrator.scratch_dir = tmp_path / "shots"

    result, _, _ = run_fake(
        tmp_path, GATE, strategy=_Script(), cfg=cfg, oracles=[BlankScreenOracle()], on_orchestrator=shots
    )
    titles = [f.title for f in result.findings if f.rule_id == "UX-BLANK-001"]
    assert len(titles) == (1 if loses_surface else 0)
    assert all(t.endswith("arka plandan dönünce") for t in titles)
