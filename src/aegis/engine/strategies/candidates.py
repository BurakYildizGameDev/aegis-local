"""Aday aksiyonlar ve tehlikeli/yasak desen politikası — TDD-1 §7.3.

Stratejiler bir ekranda "ne yapılabilir?" sorusunu buradan sorar. Her aday bir `Action` şablonu ve
ekran içinde kararlı imzasıdır (`screen_graph.action_signature`).

- `avoid_patterns` ile eşleşen öğe hiç aday olmaz.
- `dangerous_patterns` (çıkış, hesabı sil…) ile eşleşen öğe `dangerous=True` işaretlenir: stratejiler
  onu düşük olasılıkla seçer; seçilirse aksiyon `params.dangerous=True` taşır ve orkestratör ardından
  setup flow'ları yeniden çalıştırır (ör. çıkıştan sonra yeniden giriş).

Eşleştirme öğenin metni, içerik açıklaması ve kaynak kimliği üzerinden yapılır; platform adı geçmez.
"""

from __future__ import annotations

import random
import re
from collections.abc import Iterable
from dataclasses import dataclass

from aegis.core.config import ExploreSection
from aegis.core.models import Action, ActionType, Capability, ScreenState, UIElement
from aegis.engine.screen_graph import action_signature

TEXT_VALUES = ("Aegis", "test 123", "Merhaba dünya", "")


@dataclass(frozen=True)
class Candidate:
    action: Action
    signature: str
    dangerous: bool = False


class ActionPolicy:
    def __init__(self, dangerous: Iterable[str] = (), avoid: Iterable[str] = ()) -> None:
        self._dangerous = [re.compile(p) for p in dangerous]
        self._avoid = [re.compile(p) for p in avoid]

    @classmethod
    def from_config(cls, explore: ExploreSection | None) -> ActionPolicy:
        if explore is None:
            return cls()
        return cls(explore.dangerous_patterns, explore.avoid_patterns)

    @staticmethod
    def _labels(element: UIElement) -> list[str]:
        # (W9) `hint`: alanın amacı (Android EditText ipucu; Windows'ta adsız denetimin komşu etiketi).
        return [
            v
            for v in (element.text, element.content_desc, element.hint, element.locator.resource_id or "")
            if v
        ]

    def classify(self, element: UIElement) -> str:
        """`avoid` | `dangerous` | `ok`."""
        labels = self._labels(element)
        if any(p.search(label) for p in self._avoid for label in labels):
            return "avoid"
        if any(p.search(label) for p in self._dangerous for label in labels):
            return "dangerous"
        return "ok"


def build_candidates(
    screen: ScreenState,
    capabilities: frozenset[Capability],
    policy: ActionPolicy,
    rng: random.Random,
    *,
    include_back: bool = True,
    include_rotate: bool = False,
    include_scroll: bool = True,
) -> list[Candidate]:
    """Ekrandaki öğelerden aday aksiyonlar (sıra ekrandaki sırayla aynı, deterministik)."""
    can_input = Capability.INPUT_TEXT in capabilities
    can_long = Capability.LONG_PRESS in capabilities
    can_scroll = Capability.SCROLL in capabilities and include_scroll
    out: list[Candidate] = []
    seen: set[str] = set()

    def add(action: Action, dangerous: bool = False) -> None:
        sig = action_signature(action)
        if sig in seen:
            return
        seen.add(sig)
        if dangerous:
            action = action.model_copy(update={"params": {**action.params, "dangerous": True}})
        out.append(Candidate(action, sig, dangerous))

    for element in screen.elements:
        if not element.enabled:
            continue
        verdict = policy.classify(element)
        if verdict == "avoid":
            continue
        dangerous = verdict == "dangerous"
        if element.editable and can_input:
            add(
                Action(
                    action_id="",
                    type=ActionType.INPUT_TEXT,
                    target=element.locator,
                    payload=rng.choice(TEXT_VALUES),
                    origin="explorer",
                ),
                dangerous,
            )
        elif element.clickable or element.checkable:
            add(
                Action(action_id="", type=ActionType.TAP, target=element.locator, origin="explorer"),
                dangerous,
            )
        elif element.long_clickable and can_long:
            add(
                Action(action_id="", type=ActionType.LONG_PRESS, target=element.locator, origin="explorer"),
                dangerous,
            )
        if element.scrollable and can_scroll:
            add(
                Action(
                    action_id="",
                    type=ActionType.SCROLL,
                    target=element.locator,
                    params={"direction": "down"},
                    origin="explorer",
                )
            )
    if include_rotate and Capability.ROTATE in capabilities:
        add(Action(action_id="", type=ActionType.ROTATE, origin="explorer"))
    if include_back and Capability.BACK in capabilities:
        add(Action(action_id="", type=ActionType.BACK, origin="explorer"))
    return out
