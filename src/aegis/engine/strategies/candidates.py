"""Aday aksiyonlar ve tehlikeli/yasak desen politikası — TDD-1 §7.3.

Stratejiler bir ekranda "ne yapılabilir?" sorusunu buradan sorar. Her aday bir `Action` şablonu ve
ekran içinde kararlı imzasıdır (`screen_graph.action_signature`).

- `avoid_patterns` ile eşleşen öğe hiç aday olmaz.
- `dangerous_patterns` (çıkış, hesabı sil…) ile eşleşen öğe `dangerous=True` işaretlenir: stratejiler
  onu düşük olasılıkla seçer; seçilirse aksiyon `params.dangerous=True` taşır ve orkestratör ardından
  setup flow'ları yeniden çalıştırır (ör. çıkıştan sonra yeniden giriş).

Eşleştirme öğenin metni, içerik açıklaması ve kaynak kimliği üzerinden yapılır; platform adı geçmez.

(W9b) Her adayın bir **katmanı** vardır; `explore.navigation_first` açıkken strateji yeni ekran açma olasılığı
yüksek olanı önce dener:

- `OPENER` (0): etiketi üç nokta ile biten öğeye dokunma ("Ayarlar...", "Save As…"): masaüstü kuralı olarak
  diyalog açar.
- `NAVIGATION` (1): diğer dokunmalar, kaydırma, döndürme.
- `FORM` (2): metin girme ve işaretlenebilir öğeye (onay kutusu, radyo, anahtar) dokunma. Bunlar ekranı
  nadiren değiştirir; fuzz fazı formları ayrıca dener.
"""

from __future__ import annotations

import random
import re
from collections.abc import Iterable
from dataclasses import dataclass, replace

from aegis.core.config import ExploreSection
from aegis.core.models import Action, ActionType, Capability, ElementType, ScreenState, UIElement
from aegis.engine.screen_graph import action_signature
from aegis.engine.strategies.base import ScreenGraphView, keeps_leaving, leaves_app, traps_back

TEXT_VALUES = ("Aegis", "test 123", "Merhaba dünya", "")

OPENER = 0
NAVIGATION = 1
FORM = 2
_ELLIPSIS = ("...", "…")
_PAGERS = (".ViewPager", ".HorizontalScrollView")  # ViewPager2 ağaçta RecyclerView görünür
TRAP_BASE_WEIGHT = 0.1  # içeriği hiç değiştirmemiş aday da arada denenir

_BACK = Action(action_id="", type=ActionType.BACK, origin="explorer")


@dataclass(frozen=True)
class Candidate:
    action: Action
    signature: str
    dangerous: bool = False
    tier: int = NAVIGATION


def _tap_tier(element: UIElement) -> int:
    if element.checkable or element.element_type in {ElementType.CHECKBOX, ElementType.SWITCH}:
        return FORM
    labels = (element.text.strip(), element.content_desc.strip())
    return OPENER if any(label.endswith(_ELLIPSIS) for label in labels) else NAVIGATION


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

    def add(action: Action, dangerous: bool = False, tier: int = NAVIGATION) -> None:
        sig = action_signature(action)
        if sig in seen:
            return
        seen.add(sig)
        if dangerous:
            action = action.model_copy(update={"params": {**action.params, "dangerous": True}})
        out.append(Candidate(action, sig, dangerous, tier))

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
                FORM,
            )
        elif element.clickable or element.checkable:
            add(
                Action(action_id="", type=ActionType.TAP, target=element.locator, origin="explorer"),
                dangerous,
                _tap_tier(element),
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
                    params={"direction": "right" if _is_pager(element) else "down"},
                    origin="explorer",
                )
            )
    if include_rotate and Capability.ROTATE in capabilities:
        add(Action(action_id="", type=ActionType.ROTATE, origin="explorer"))
    if include_back and Capability.BACK in capabilities:
        add(Action(action_id="", type=ActionType.BACK, origin="explorer"))
    return out


def _is_pager(element: UIElement) -> bool:
    return (element.locator.class_name or "").endswith(_PAGERS)


def with_sideways(here: str, candidates: list[Candidate], graph: ScreenGraphView) -> list[Candidate]:
    """Aşağı kaydırması denenip hiçbir şeyi değiştirmeyen öğeye yana kaydırma adayı ekler (ADR 0074).

    Yana kayan sayfalar (Compose `HorizontalPager`, ViewPager2) ağaçta yönünü bildirmiyor; yalnız
    "kaydırılabilir" görünüyorlar."""
    out: list[Candidate] = []
    for c in candidates:
        out.append(c)
        if (
            c.action.type is ActionType.SCROLL
            and c.action.params.get("direction") == "down"
            and graph.tried_count(here, c.signature)
            and not graph.changed_count(here, c.signature)
        ):
            action = c.action.model_copy(update={"params": {**c.action.params, "direction": "right"}})
            out.append(replace(c, action=action, signature=action_signature(action)))
    return out


def trap_exit(
    screen: ScreenState,
    graph: ScreenGraphView,
    capabilities: frozenset[Capability],
    policy: ActionPolicy,
    rng: random.Random,
) -> Action | None:
    """Ekran sınırı doldu ama BACK işe yaramıyor: ilerleten adayı seçer (ADR 0039 eki).

    Sayfaları aynı ekran kimliğini taşıyan tanıtım sihirbazında keşfin kalanı BACK ile geçiyordu. Önce hiç
    denenmemiş aday (son sayfadaki "Bitti"), yoksa ekranın içeriğini en sık değiştiren ("İleri") ağırlıklı
    rastgele seçilir.

    BACK uygulamayı kapatıyorsa da aynısı yapılır (ADR 0064): uygulama aynı ekranda yeniden açıldığından sayaç
    sıfırlanmıyor, 2 saatlik Windows koşusunda ana pencere 1327 kez kapatılıyordu. None: tuzak değil
    ya da aday yok; çağıran BACK yapar."""
    here = screen.screen_hash
    back = action_signature(_BACK)
    if Capability.BACK in capabilities and not (
        traps_back(graph, here, back) or leaves_app(graph, here, back)
    ):
        return None
    candidates = [
        c
        for c in build_candidates(screen, capabilities, policy, rng, include_back=False)
        if not c.dangerous and graph.faulty_count(here, c.signature) == 0
    ]
    if not candidates:
        return None
    candidates = [c for c in candidates if not keeps_leaving(graph, here, c.signature)] or candidates
    untried = [c for c in candidates if graph.tried_count(here, c.signature) == 0]
    if untried:
        return rng.choice(untried).action
    weights = [
        TRAP_BASE_WEIGHT + graph.changed_count(here, c.signature) / graph.tried_count(here, c.signature)
        for c in candidates
    ]
    return rng.choices(candidates, weights)[0].action
