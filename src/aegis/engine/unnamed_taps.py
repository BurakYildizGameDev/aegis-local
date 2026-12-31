"""Adı olmayan dokunulabilir öğeler — ADR 0094 (UX-A11Y-001).

Ekran okuyucu bir düğmeyi kendi metni, açıklaması ya da içindeki yazılarla okur. Hiçbiri yoksa kullanıcı
yalnız "düğme" duyar. `UnnamedTaps` koşu boyunca görülen ekranları izler, sonunda `summary()` ile hepsini
bir kez verir.

Kaçan bulgu, yanlış uyarıya tercih edildi: üstünde ya da içinde yazı duran öğe, büyük kaplama (menü
arkasındaki karartma), kenarda kırpılan satır, ezilmiş olabilecek basık öğe, boş metin alanı, web
içeriği ve yalnız bir kez adsız görülen öğe sayılmaz.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from aegis.core.models import Bounds, ElementType, ScreenState, UIElement
from aegis.engine.visual_screen import is_visual

MIN_SIGHTINGS = 2  # ekran yüklenirken okunan ağaçta yazılar henüz olmayabilir
MIN_SIDE_PX = 24  # daha küçüğü dokunulacak bir öğe değil, yerleşim kalıntısıdır
SQUEEZED_SIDE_PX = 48  # yazısı alt öğede duran düğme bundan kısaysa ezilmiş ya da kesilmiş olabilir
SQUEEZED_RATIO = 2  # uzun kenarı kısa kenarının bu katını aşan böyle bir öğe de yazılı satır olabilir
MAX_COVER = 0.25  # ekranın bu kadarını kaplayan öğe düğme değil, kaplama ya da kaptır
MAX_ITEMS = 20  # olay günlüğüne yazılan öğe sayısı; toplam ayrıca verilir


def unnamed_taps(screen: ScreenState, screen_size: tuple[int, int] | None = None) -> list[UIElement]:
    """Ekrandaki adsız dokunulabilir öğeler (yalnız hedef uygulamanın kendi ağacı). `screen_size`: cihazın
    doğal yöndeki boyutu; alt kenarda kırpılan öğeyi tanımak için."""
    if not screen.is_target_app or not screen.tree_available:
        return []
    named = [e for e in screen.elements if _has_name(e)]
    web = [e.locator.structural_path for e in screen.elements if e.element_type is ElementType.WEBVIEW]
    lists = [e for e in screen.elements if e.scrollable]
    area = _screen_area(screen)
    bottom = _bottom(screen, screen_size)
    return [
        e
        for e in screen.elements
        if _is_button(e, screen.foreground_app)
        and not _has_name(e)
        and min(e.bounds.x2 - e.bounds.x1, e.bounds.y2 - e.bounds.y1) >= MIN_SIDE_PX
        and e.bounds.area < MAX_COVER * area
        and not _clipped(e, lists, bottom)
        and not _squeezed(e)
        and (_names_itself(e) or not _cut_at_side(e, screen, screen_size))
        and not any(_inside(e.locator.structural_path, path) for path in web)
        and not any(
            _inside(n.locator.structural_path, e.locator.structural_path) or _within(n.bounds, e.bounds)
            for n in named
        )
    ]


def _is_button(element: UIElement, app: str) -> bool:
    """Onay kutusu ve anahtarın adı çoğu zaman yanındaki yazıdır; yazı alanının adı ipucudur. İkisi de ayrı
    kural ister, burada sayılmaz. Yazısı boş metin öğesi de sayılmaz: içeriği o an boştur."""
    return (
        element.clickable
        and element.enabled
        and element.element_type is not ElementType.TEXT
        and not (element.editable or element.checkable or element.scrollable or is_visual(element))
        and element.attributes.get("package", app) == app
    )


def _has_name(element: UIElement) -> bool:
    return any(value.strip() for value in (element.text, element.content_desc, element.hint))


def _inside(path: str | None, parent: str | None) -> bool:
    return bool(path and parent) and str(path).startswith(f"{parent}/")


def _within(inner: Bounds, outer: Bounds) -> bool:
    return inner.x1 >= outer.x1 and inner.y1 >= outer.y1 and inner.x2 <= outer.x2 and inner.y2 <= outer.y2


def _clipped(element: UIElement, lists: list[UIElement], bottom: int | None) -> bool:
    """Öğe kaydırılan alanın ya da ekranın kenarında mı kesildi? Yazısı görünmeyen kısımda olabilir."""
    box = element.bounds
    if box.y1 <= 0 or (bottom is not None and box.y2 >= bottom):
        return True
    for area in lists:
        if _inside(element.locator.structural_path, area.locator.structural_path):
            edge = area.bounds
            if box.y1 <= edge.y1 or box.y2 >= edge.y2 or (box.x1 <= edge.x1) != (box.x2 >= edge.x2):
                return True
    return False


def _bottom(screen: ScreenState, size: tuple[int, int] | None) -> int | None:
    if screen.viewport is not None:
        return screen.viewport.y2
    if size is None:
        return None
    turned = max((e.bounds.x2 for e in screen.elements), default=0) > size[0]
    return size[0] if turned else size[1]


def _squeezed(element: UIElement) -> bool:
    """Yer yetmeyince düğme ezilir ya da kesilir; alt öğedeki yazısı ağaçtan da düşer. Adını kendi taşıyan
    öğe (resim düğmesi, kimlikli Button) bu yolla adını yitirmez; kimliksiz Button Compose'dur."""
    if _names_itself(element):
        return False
    box = element.bounds
    short, long = sorted((box.x2 - box.x1, box.y2 - box.y1))
    return short < SQUEEZED_SIDE_PX or long > SQUEEZED_RATIO * short


def _names_itself(element: UIElement) -> bool:
    name = element.locator.class_name or ""
    if name.endswith(("ImageButton", "ImageView")):
        return True
    return bool(element.locator.resource_id) and name.endswith("Button")


def _cut_at_side(element: UIElement, screen: ScreenState, size: tuple[int, int] | None) -> bool:
    """Ekranın yan kenarına değen, eninden uzun öğe: bir bölümü ekranın dışında kalmış olabilir."""
    box = element.bounds
    if box.x2 - box.x1 >= box.y2 - box.y1:
        return False
    if screen.viewport is not None:
        return box.x1 <= screen.viewport.x1 or box.x2 >= screen.viewport.x2
    if size is None:
        return box.x1 <= 0
    turned = max((e.bounds.x2 for e in screen.elements), default=0) > size[0]
    return box.x1 <= 0 or box.x2 >= (size[1] if turned else size[0])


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
    _shown: set[tuple[str, str]] = field(default_factory=set)  # (pencere, küme) → görüntüsü istendi

    def observe(self, screen: ScreenState, screen_size: tuple[int, int] | None = None) -> list[UIElement]:
        """Bu ekranda ilk kez kesinleşen kümelerin öğeleri: ekran görüntüsü şimdi alınmalı."""
        if not screen.is_target_app or not screen.tree_available:
            return []
        unnamed = {_ident(e): e for e in unnamed_taps(screen, screen_size)}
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
                    "group": _group(element),
                },
            )
        sure = [
            (ident, e)
            for ident, e in unnamed.items()
            if self._sightings[screen.screen_hash, ident] >= MIN_SIGHTINGS
            and (screen.screen_hash, ident) not in self._named
        ]
        fresh = {_group(e) for _, e in sure if (screen.window_name, _group(e)) not in self._shown}
        self._shown.update((screen.window_name, g) for g in fresh)
        return [e for _, e in sure if _group(e) in fresh]

    def summary(self) -> dict[str, Any] | None:
        """Bildirilecek öğeler; yoksa None. Aynı kaptaki benzer düğmeler (tuş takımı, simge ızgarası) tek
        kümedir; `count` kümede kaç ayrı düğme olduğudur."""
        found: dict[tuple[str, str], dict[str, Any]] = {}
        members: dict[tuple[str, str], set[str]] = {}
        for key, item in self._items.items():
            if self._sightings[key] >= MIN_SIGHTINGS and key not in self._named:
                group = (item["window_name"], item["group"])
                found.setdefault(group, {k: v for k, v in item.items() if k != "group"})
                members.setdefault(group, set()).add(key[1])
        if not found:
            return None
        items = [{**found[k], "count": len(members[k])} for k in sorted(found)]
        return {"total": len(items), "items": items[:MAX_ITEMS]}


def _ident(element: UIElement) -> str:
    """Listedeki satırların düğmeleri aynı resource-id'yi taşır: tek öğe sayılır."""
    locator = element.locator
    return locator.resource_id or f"{locator.class_name}@{locator.structural_path}"


def _group(element: UIElement) -> str:
    """Kimliği olmayan öğede kap ve sınıf: tuş takımının tuşları ayrı ayrı listelenmez."""
    locator = element.locator
    parent = (locator.structural_path or "").rpartition("/")[0]
    return locator.resource_id or f"{locator.class_name}@{parent}/*"
