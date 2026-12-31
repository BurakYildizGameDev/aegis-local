"""Kusurlu dokunulabilir öğeleri koşu boyunca sayar — ADR 0094, ADR 0097.

Hangi öğenin kusurlu olduğuna kural karar verir; burada yalnız tekrar, kümeleme ve "ilk kez kesinleşti"
bilgisi tutulur. `summary()` koşu sonunda hepsini bir kez verir.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterable
from typing import Any

from aegis.core.models import ScreenState, UIElement

MIN_SIGHTINGS = 2  # ekran yüklenirken okunan ağaç eksik olabilir
MAX_ITEMS = 20  # olay günlüğüne yazılan öğe sayısı; toplam ayrıca verilir


class TapWatch:
    def __init__(self) -> None:
        self._sightings: Counter[tuple[str, str]] = Counter()  # (ekran, öğe) → kusurlu görülme
        self._cleared: set[tuple[str, str]] = set()  # aynı ekranda kusursuz da görülen öğeler
        self._items: dict[tuple[str, str], dict[str, Any]] = {}
        self._shown: set[tuple[str, str]] = set()  # (pencere, küme) → görüntüsü istendi

    def record(
        self,
        screen: ScreenState,
        faulty: Iterable[UIElement],
        fine: Iterable[UIElement],
        extra: Callable[[UIElement], dict[str, Any]] | None = None,
    ) -> list[UIElement]:
        """Ekranı işler; ilk kez kesinleşen kümelerin öğelerini döndürür (görüntüsü şimdi alınmalı).
        `extra`: öğenin kaydına eklenecek kurala özel alanlar."""
        found = {ident(e): e for e in faulty}
        self._cleared.update((screen.screen_hash, ident(e)) for e in fine)
        for name, element in found.items():
            key = (screen.screen_hash, name)
            self._sightings[key] += 1
            self._items.setdefault(
                key,
                {
                    "window_name": screen.window_name,
                    "resource_id": element.locator.resource_id or "",
                    "class_name": element.locator.class_name or "",
                    "bounds": element.bounds.model_dump(),
                    **(extra(element) if extra is not None else {}),
                    "group": _group(element),
                },
            )
        sure = [e for name, e in found.items() if self._sure((screen.screen_hash, name))]
        fresh = {_group(e) for e in sure if (screen.window_name, _group(e)) not in self._shown}
        self._shown.update((screen.window_name, g) for g in fresh)
        return [e for e in sure if _group(e) in fresh]

    def summary(self) -> dict[str, Any] | None:
        """Bildirilecek öğeler; yoksa None. Aynı kaptaki benzer düğmeler (tuş takımı, simge ızgarası) tek
        kümedir; `count` kümede kaç ayrı düğme olduğudur."""
        found: dict[tuple[str, str], dict[str, Any]] = {}
        members: dict[tuple[str, str], set[str]] = {}
        for key, item in self._items.items():
            if self._sure(key):
                group = (item["window_name"], item["group"])
                found.setdefault(group, {k: v for k, v in item.items() if k != "group"})
                members.setdefault(group, set()).add(key[1])
        if not found:
            return None
        items = [{**found[k], "count": len(members[k])} for k in sorted(found)]
        return {"total": len(items), "items": items[:MAX_ITEMS]}

    def _sure(self, key: tuple[str, str]) -> bool:
        return self._sightings[key] >= MIN_SIGHTINGS and key not in self._cleared


def ident(element: UIElement) -> str:
    """Listedeki satırların düğmeleri aynı resource-id'yi taşır: tek öğe sayılır."""
    locator = element.locator
    return locator.resource_id or f"{locator.class_name}@{locator.structural_path}"


def _group(element: UIElement) -> str:
    """Kimliği olmayan öğede kap ve sınıf: tuş takımının tuşları ayrı ayrı listelenmez."""
    locator = element.locator
    parent = (locator.structural_path or "").rpartition("/")[0]
    return locator.resource_id or f"{locator.class_name}@{parent}/*"
