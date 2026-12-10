"""`weighted_novelty` — TDD-1 §7.3: derin uygulamalar için ağırlıklı seçim.

Her adayın ağırlığı:
- denenmemiş: +3; her deneme ağırlığı azaltır (1 / (1 + 0.5·deneme));
- geçmişte az ziyaret edilmiş (≤ 2) ekranlara götürdüyse +2 × o hedeflerin oranı (yenilik);
- dış uygulamaya götürdüyse ×0.05; çökme/ANR'ye karıştıysa ×0.3^n;
- tehlikeli (`dangerous_patterns`): × `dangerous_probability` (en az 0.01: düşük ama sıfır değil);
- BACK taban ağırlığı 0.3.
Seçim tohumlu `rng.choices` ile yapılır.
"""

from __future__ import annotations

import random
from typing import ClassVar

from aegis.core.config import ExploreSection
from aegis.core.models import Action, Capability, DeviceInfo, ScreenState
from aegis.engine.strategies.base import BudgetView, ExplorationStrategy, ScreenGraphView
from aegis.engine.strategies.candidates import ActionPolicy, Candidate, build_candidates
from aegis.engine.strategies.coordinate_grid import CoordinateGrid

NOVEL_VISITS = 2


class WeightedNovelty(ExplorationStrategy):
    name: ClassVar[str] = "weighted_novelty"

    def __init__(self, capabilities: frozenset[Capability], explore: ExploreSection | None = None) -> None:
        self.capabilities = capabilities
        self.policy = ActionPolicy.from_config(explore)
        self.dangerous_p = max(explore.dangerous_probability if explore else 0.05, 0.01)
        self.grid = CoordinateGrid(capabilities, explore)

    def on_device(self, device: DeviceInfo) -> None:
        self.grid.on_device(device)

    def weight(self, here: str, c: Candidate, graph: ScreenGraphView) -> float:
        tried = graph.tried_count(here, c.signature)
        w = 0.3 if c.signature == "back" else 1.0
        if tried == 0:
            w += 3.0
        targets = graph.targets(here, c.signature)
        if targets:
            novel = sum(1 for t in targets if graph.visit_count(t) <= NOVEL_VISITS and graph.is_target(t))
            w += 2.0 * novel / len(targets)
            if any(not graph.is_target(t) for t in targets):
                w *= 0.05
        w /= 1.0 + 0.5 * tried
        w *= 0.3 ** graph.faulty_count(here, c.signature)
        if c.dangerous:
            w *= self.dangerous_p
        return w

    def next_action(
        self, screen: ScreenState, graph: ScreenGraphView, rng: random.Random, budget: BudgetView
    ) -> Action | None:
        if not screen.tree_available:
            return self.grid.next_action(screen, graph, rng, budget)
        candidates = build_candidates(screen, self.capabilities, self.policy, rng, include_rotate=True)
        if not candidates:
            return None
        weights = [self.weight(screen.screen_hash, c, graph) for c in candidates]
        return rng.choices(candidates, weights=weights, k=1)[0].action
