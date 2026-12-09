"""Keşif stratejisi arayüzü — TDD-2 §5 "Keşif Stratejisi Arayüzü".

`ScreenGraph` (A3) ve `Budget` (A2) motor tipleridir; strateji onların yalnızca okuduğu dar
kısmını görür. Somut sınıflar bu protokolleri yapısal olarak karşılar; ihtiyaç doğdukça
protokollere ÜYE EKLENİR (eklemeli değişiklik).
"""

from __future__ import annotations

import random
from abc import ABC, abstractmethod
from typing import ClassVar, Protocol

from aegis.core.models import Action, ActionResult, ScreenState


class ScreenGraphView(Protocol):
    def visit_count(self, screen_hash: str) -> int: ...

    def tried_count(self, screen_hash: str, element_id: str) -> int: ...


class BudgetView(Protocol):
    @property
    def remaining_s(self) -> float: ...

    @property
    def actions_done(self) -> int: ...


class ExplorationStrategy(ABC):
    name: ClassVar[str]

    @abstractmethod
    def next_action(
        self, screen: ScreenState, graph: ScreenGraphView, rng: random.Random, budget: BudgetView
    ) -> Action | None:
        """None → strateji bu ekranda yapacak bir şey bulamadı (orkestratör BACK/RESET dener)."""

    def on_result(self, action: Action, result: ActionResult, new_screen: ScreenState) -> None:
        """Strateji kendi iç modelini (ör. ödül/ziyaret sayıları) günceller. Varsayılan: no-op."""
        return None
