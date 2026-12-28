"""Uçtan uca (sahte sürücü): çizimi duran oyun yeniden başlatılmadan önce bildirilir (UX-FREEZE-001)."""

from __future__ import annotations

import random
from pathlib import Path
from typing import Any

import pytest

from aegis.core.config import RunConfig
from aegis.core.models import Action, ActionType, ScreenState, TelemetrySnapshot
from aegis.drivers.fake.driver import FakeDriver
from aegis.engine.strategies.base import BudgetView, ExplorationStrategy, ScreenGraphView
from aegis.oracles.frozen_picture import FrozenPictureOracle

from .helpers import run_fake
from .test_a6_scenarios import GATE


class _Tapper(ExplorationStrategy):
    name = "tapper"

    def next_action(
        self, screen: ScreenState, graph: ScreenGraphView, rng: random.Random, budget: BudgetView
    ) -> Action:
        way = f"{budget.actions_done % 4}"
        return Action(action_id="", type=ActionType.SWIPE, params={"direction": way}, origin="explorer")


@pytest.mark.parametrize(
    ("frozen_after", "fps", "edge", "found"),
    [(5, 14.0, False, 1), (5, 14.0, True, 1), (10_000, 14.0, False, 0), (5, 2.0, False, 0)],
)
def test_game_that_stops_drawing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, frozen_after: int, fps: float, edge: bool, found: int
) -> None:
    samples = 0
    real_screen, real_telemetry = FakeDriver.get_screen, FakeDriver.collect_telemetry

    def get_screen(self: FakeDriver) -> ScreenState:
        return real_screen(self).model_copy(update={"tree_available": False, "elements": ()})

    def telemetry(self: FakeDriver) -> TelemetrySnapshot:
        nonlocal samples
        samples += 1
        drawing = samples <= frozen_after
        metrics = {"surface_new_frames": 80.0 if drawing else 0.0, "surface_fps": fps if drawing else 0.0}
        if edge and samples == frozen_after + 1:  # donma ölçüm aralığına düştü
            metrics = {"surface_new_frames": 1.0, "surface_fps": 0.0}
        snapshot = real_telemetry(self)
        return snapshot.model_copy(update={"metrics": {**snapshot.metrics, **metrics}})

    monkeypatch.setattr(FakeDriver, "get_screen", get_screen)
    monkeypatch.setattr(FakeDriver, "collect_telemetry", telemetry)
    cfg: Any = RunConfig.model_validate(
        {
            "run": {"duration_s": 120, "settle_ms": 100, "phases": ["explore"]},
            "explore": {
                "stuck_after_actions": 27
            },  # donmadan sonra kuralın kendi başına yetişemeyeceği kadar az
            "evidence": {"enabled": False},
        }
    )
    result, events, _ = run_fake(tmp_path, GATE, strategy=_Tapper(), cfg=cfg, oracles=[FrozenPictureOracle()])
    assert len([f for f in result.findings if f.rule_id == "UX-FREEZE-001"]) == found
    assert any(e.kind == "recovery" for e in events)  # oyun sonunda yine kurtarıldı
