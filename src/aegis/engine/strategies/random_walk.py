"""`random_walk` — TDD-1 §7.3 taban çizgisi stratejisi.

Etkileşimli öğeler arasından eşit olasılıklı seçim; %5 BACK. Sürücü `ROTATE` yeteneğini
bildiriyorsa %5 döndürme (A2: fuzz/stres motorları gelene kadar yaşam döngüsü hatalarını da
yakalayabilsin). Platform adı bilinmez; yalnızca yetenek bayraklarına bakılır (K1, ADR 0005).
"""

from __future__ import annotations

import random
from typing import ClassVar

from aegis.core.models import Action, ActionType, Capability, ScreenState
from aegis.engine.strategies.base import BudgetView, ExplorationStrategy, ScreenGraphView

TEXT_VALUES = ("Aegis", "test 123", "Merhaba dünya", "")


class RandomWalk(ExplorationStrategy):
    name: ClassVar[str] = "random_walk"

    def __init__(
        self, capabilities: frozenset[Capability], back_p: float = 0.05, rotate_p: float = 0.05
    ) -> None:
        self._can_back = Capability.BACK in capabilities
        self._can_rotate = Capability.ROTATE in capabilities
        self._can_input = Capability.INPUT_TEXT in capabilities
        self.back_p = back_p
        self.rotate_p = rotate_p

    def next_action(
        self, screen: ScreenState, graph: ScreenGraphView, rng: random.Random, budget: BudgetView
    ) -> Action | None:
        roll = rng.random()
        if self._can_back and roll < self.back_p:
            return Action(action_id="", type=ActionType.BACK, origin="explorer")
        if self._can_rotate and roll < self.back_p + self.rotate_p:
            return Action(action_id="", type=ActionType.ROTATE, origin="explorer")
        candidates = [
            e
            for e in screen.elements
            if e.enabled and (e.clickable or e.long_clickable or (e.editable and self._can_input))
        ]
        if not candidates:
            return None
        element = rng.choice(candidates)
        if element.editable and self._can_input:
            return Action(
                action_id="",
                type=ActionType.INPUT_TEXT,
                target=element.locator,
                payload=rng.choice(TEXT_VALUES),
                origin="explorer",
            )
        return Action(action_id="", type=ActionType.TAP, target=element.locator, origin="explorer")
