"""`random_walk` — TDD-1 §7.3 taban çizgisi stratejisi.

Etkileşimli öğeler arasından eşit olasılıklı seçim; %5 BACK. Sürücü `ROTATE` yeteneğini
bildiriyorsa %5 döndürme (A2: fuzz/stres motorları gelene kadar yaşam döngüsü hatalarını da
yakalayabilsin). Platform adı bilinmez; yalnızca yetenek bayraklarına bakılır (K1, ADR 0005).
A6: `avoid_patterns` öğeleri hiç, `dangerous_patterns` öğeleri `dangerous_probability` ile seçilir.
"""

from __future__ import annotations

import random
from typing import ClassVar

from aegis.core.config import ExploreSection
from aegis.core.models import Action, ActionType, Capability, ScreenState
from aegis.engine.strategies.base import BudgetView, ExplorationStrategy, ScreenGraphView
from aegis.engine.strategies.candidates import TEXT_VALUES, ActionPolicy

__all__ = ["TEXT_VALUES", "RandomWalk"]


class RandomWalk(ExplorationStrategy):
    name: ClassVar[str] = "random_walk"

    def __init__(
        self,
        capabilities: frozenset[Capability],
        explore: ExploreSection | None = None,
        back_p: float = 0.05,
        rotate_p: float = 0.05,
    ) -> None:
        self._can_back = Capability.BACK in capabilities
        self._can_rotate = Capability.ROTATE in capabilities
        self._can_input = Capability.INPUT_TEXT in capabilities
        self.back_p = back_p
        self.rotate_p = rotate_p
        self.policy = ActionPolicy.from_config(explore)
        self.dangerous_p = explore.dangerous_probability if explore else 1.0

    def next_action(
        self, screen: ScreenState, graph: ScreenGraphView, rng: random.Random, budget: BudgetView
    ) -> Action | None:
        roll = rng.random()
        if self._can_back and roll < self.back_p:
            return Action(action_id="", type=ActionType.BACK, origin="explorer")
        if self._can_rotate and roll < self.back_p + self.rotate_p:
            return Action(action_id="", type=ActionType.ROTATE, origin="explorer")
        candidates = []
        risky = []
        for e in screen.elements:
            if not (e.enabled and (e.clickable or e.long_clickable or (e.editable and self._can_input))):
                continue
            verdict = self.policy.classify(e)
            if verdict == "ok":
                candidates.append(e)
            elif verdict == "dangerous":
                risky.append(e)
        dangerous = bool(risky) and rng.random() < self.dangerous_p
        pool = risky if dangerous else candidates
        if not pool:
            return None
        element = rng.choice(pool)
        params = {"dangerous": True} if dangerous else {}
        if element.editable and self._can_input:
            return Action(
                action_id="",
                type=ActionType.INPUT_TEXT,
                target=element.locator,
                payload=rng.choice(TEXT_VALUES),
                params=params,
                origin="explorer",
            )
        return Action(
            action_id="", type=ActionType.TAP, target=element.locator, params=params, origin="explorer"
        )
