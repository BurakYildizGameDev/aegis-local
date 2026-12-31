"""Adı olmayan dokunulabilir öğeler — ADR 0094 (UX-A11Y-001).

Ekran okuyucu bir düğmeyi kendi metni, açıklaması ya da içindeki yazılarla okur. Hiçbiri yoksa kullanıcı
yalnız "düğme" duyar. `UnnamedTaps` koşu boyunca görülen ekranları izler, sonunda `summary()` ile hepsini
bir kez verir.

Kaçan bulgu, yanlış uyarıya tercih edildi: üstünde ya da içinde yazı duran öğe, büyük kaplama (menü
arkasındaki karartma), web içeriği ve yalnız bir kez adsız görülen öğe sayılmaz.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from aegis.core.models import Bounds, ElementType, ScreenState, UIElement
from aegis.engine.visual_screen import is_visual

MIN_SIGHTINGS = 2  # ekran yüklenirken okunan ağaçta yazılar henüz olmayabilir
MIN_SIDE_PX = 16  # daha küçüğü dokunulacak bir öğe değil, yerleşim kalıntısıdır
MAX_COVER = 0.25  # ekranın bu kadarını kaplayan öğe düğme değil, kaplama ya da kaptır
MAX_ITEMS = 20  # olay günlüğüne yazılan öğe sayısı; toplam ayrıca verilir


def unnamed_taps(screen: ScreenState) -> list[UIElement]:
    """Ekrandaki adsız dokunulabilir öğeler (yalnız hedef uygulamanın kendi ağacı)."""
    if not screen.is_target_app or not screen.tree_available:
        return []
    named = [e for e in screen.elements if _has_name(e)]
    web = [e.locator.structural_path for e in screen.elements if e.element_type is ElementType.WEBVIEW]
    area = _screen_area(screen)
    return [
        e
        for e in screen.elements
        if _is_button(e, screen.foreground_app)
        and not _has_name(e)
        and min(e.bounds.x2 - e.bounds.x1, e.bounds.y2 - e.bounds.y1) >= MIN_SIDE_PX
        and e.bounds.area < MAX_COVER * area
        and not any(_inside(e.locator.structural_path, path) for path in web)
        and not any(
            _inside(n.locator.structural_path, e.locator.structural_path) or _within(n.bounds, e.bounds)
            for n in named
        )
    ]


def _is_button(element: UIElement, app: str) -> bool:
    """Onay kutusu ve anahtarın adı çoğu zaman yanındaki yazıdır; yazı alanının adı ipucudur. İkisi de ayrı
    kural ister, burada sayılmaz."""
    return (
        element.clickable
        and element.enabled
        and not (element.editable or element.checkable or element.scrollable or is_visual(element))
        and element.attributes.get("package", app) == app
    )


def _has_name(element: UIElement) -> bool:
    return any(value.strip() for value in (element.text, element.content_desc, element.hint))


def _inside(path: str | None, parent: str | None) -> bool:
    return bool(path and parent) and str(path).startswith(f"{parent}/")


def _within(inner: Bounds, outer: Bounds) -> bool:
    return inner.x1 >= outer.x1 and inner.y1 >= outer.y1 and inner.x2 <= outer.x2 and inner.y2 <= outer.y2


def _screen_area(screen: ScreenState) -> int:
    if screen.viewport is not None:
        return screen.viewport.area
    right = max((e.bounds.x2 for e in screen.elements), default=0)
    bottom = max((e.bounds.y2 for e in screen.elements), default=0)
    return right * bottom


@dataclass
class UnnamedTaps:
    """Koşu boyunca toplar. Aynı ekranda sonradan adıyla görülen öğe elenir."""

    _sightings: Counter[tuple[str, str]] = field(default_factory=Counter)  # (ekran, öğe) → adsız görülme
    _named: set[tuple[str, str]] = field(default_factory=set)
    _items: dict[tuple[str, str], dict[str, Any]] = field(default_factory=dict)

    def observe(self, screen: ScreenState) -> None:
        if not screen.is_target_app or not screen.tree_available:
            return
        unnamed = {_ident(e): e for e in unnamed_taps(screen)}
        for element in screen.elements:
            ident = _ident(element)
            if element.clickable and ident not in unnamed:
                self._named.add((screen.screen_hash, ident))
        for ident, element in unnamed.items():
            key = (screen.screen_hash, ident)
            self._sightings[key] += 1
            self._items.setdefault(
                key,
                {
                    "window_name": screen.window_name,
                    "resource_id": element.locator.resource_id or "",
                    "class_name": element.locator.class_name or "",
                    "bounds": element.bounds.model_dump(),
                    "ident": ident,
                },
            )

    def summary(self) -> dict[str, Any] | None:
        """Bildirilecek öğeler; yoksa None. Aynı öğe birden çok ekran hâlinde görülse de bir kez sayılır."""
        found: dict[tuple[str, str], dict[str, Any]] = {}
        for key, item in self._items.items():
            if self._sightings[key] >= MIN_SIGHTINGS and key not in self._named:
                shown = {k: v for k, v in item.items() if k != "ident"}
                found.setdefault((item["window_name"], item["ident"]), shown)
        if not found:
            return None
        items = [found[k] for k in sorted(found)]
        return {"total": len(items), "items": items[:MAX_ITEMS]}


def _ident(element: UIElement) -> str:
    """Listedeki satırların düğmeleri aynı resource-id'yi taşır: tek öğe sayılır."""
    locator = element.locator
    return locator.resource_id or f"{locator.class_name}@{locator.structural_path}"
