"""48 dp altındaki dokunulabilir öğeler — ADR 0097 (UX-A11Y-002).

Android erişilebilirlik yönergesi dokunma hedeflerinin en az 48x48 dp olmasını bekler. `small_taps` tek bir
ekrandaki küçük hedefleri seçer, `SmallTaps` koşu boyunca izler. Yalnız iki kenarı da kısa olan öğe
bildirilir: alçak ama geniş satıra isabet ettirmek kolaydır. Kırpılmış kenar öğeleri, çok ince çizgiler,
onay kutuları ve anahtarlar, metin içi bağlantılar, WebView içeriği ve yeterince büyük dokunulabilir üst
öğelerin içindeki alt öğeler sayılmaz. Takvim ve oyun tahtası gibi eş boylu kutulardan oluşan ızgara ile
Android kütüphanesinin arama temizleme düğmesi de sayılmaz: boyutlarını uygulama seçmez.
"""

from __future__ import annotations

from typing import Any

from aegis.core.models import ElementType, ScreenState, UIElement
from aegis.engine.tap_watch import TapWatch
from aegis.engine.unnamed_taps import _bottom, _clipped, _cut_at_side, _inside
from aegis.engine.visual_screen import is_visual

MIN_TARGET_DP = 48  # dokunma hedefi için önerilen en küçük kenar (dp)
MIN_SIDE_DP = 8  # bundan kısa kenarlı öğe çizgi ya da gizli öğedir
BASELINE_DPI = 160  # 1 dp = 1 px taban ekran yoğunluğu
ROUNDING_PX = 1  # dp → px yuvarlama payı
GRID_CELLS = 28  # ekranda bu kadar eş boylu öğe varsa takvim ya da tahtadır (en kısa ay 28 gün)
GRID_SLACK_PX = 2  # ızgara sütunları yuvarlamayla bu kadar farklı olabilir
LIBRARY_IDS = (":id/search_close_btn",)  # androidx SearchView'un kendi düğmesi


def small_taps(
    screen: ScreenState,
    dpi: int,
    screen_size: tuple[int, int] | None = None,
) -> list[UIElement]:
    """İki kenarı da 48 dp'den kısa olan dokunulabilir öğeler (yalnız hedef uygulamanın kendi ağacı).

    `dpi`: cihazın ekran yoğunluğu (<= 0 ise boş liste döner). `screen_size`: cihazın doğal yöndeki boyutu;
    viewport yokken alt kenarda kırpılan öğeyi tanımak için.
    """
    if dpi <= 0 or not screen.is_target_app or not screen.tree_available:
        return []
    min_target_px = _dp_to_px(MIN_TARGET_DP, dpi)
    min_side_px = _dp_to_px(MIN_SIDE_DP, dpi)
    app = screen.foreground_app
    web = [e.locator.structural_path for e in screen.elements if e.element_type is ElementType.WEBVIEW]
    lists = [e for e in screen.elements if e.scrollable]
    large_parents = [
        e.locator.structural_path for e in screen.elements if _is_large_parent(e, app, min_target_px)
    ]
    bottom = _bottom(screen, screen_size)
    found = [
        e
        for e in screen.elements
        if _is_target(e, app)
        and _is_small_target(e, min_side_px, min_target_px)
        and not _clipped(e, lists, bottom)
        and not _cut_at_side(e, screen, screen_size)
        and not (e.locator.resource_id or "").endswith(LIBRARY_IDS)
        and not any(_inside(e.locator.structural_path, path) for path in web)
        and not any(_inside(e.locator.structural_path, path) for path in large_parents)
    ]
    return [e for e in found if not _in_grid(e, screen.elements)]


def _dp_to_px(dp: int, dpi: int) -> float:
    return dp * dpi / BASELINE_DPI


def _short_side(element: UIElement) -> int:
    return min(_size(element))


def _long_side(element: UIElement) -> int:
    return max(_size(element))


def _in_grid(element: UIElement, elements: tuple[UIElement, ...]) -> bool:
    """Aynı sınıftan, eş boylu en az 28 öğeden biri mi? Seçilemeyen günler de sayılır."""
    width, height = _size(element)
    cells = 0
    for other in elements:
        w, h = _size(other)
        if (
            other.locator.class_name == element.locator.class_name
            and abs(w - width) <= GRID_SLACK_PX
            and abs(h - height) <= GRID_SLACK_PX
        ):
            cells += 1
    return cells >= GRID_CELLS


def _size(element: UIElement) -> tuple[int, int]:
    box = element.bounds
    return box.x2 - box.x1, box.y2 - box.y1


def _is_target(element: UIElement, app: str) -> bool:
    """Hedef uygulamaya ait, etkin ve dokunulabilir hedef mi? Metin içi bağlantı, yazı alanı, kaydırılan
    öğe ve WebView sayılmaz. Onay kutusu ve anahtarda dokunuşu çoğu zaman yanındaki satır da alır."""
    return (
        element.clickable
        and element.enabled
        and element.element_type not in (ElementType.TEXT, ElementType.WEBVIEW)
        and not (element.editable or element.checkable or element.scrollable or is_visual(element))
        and element.attributes.get("package", app) == app
    )


def _is_small_target(element: UIElement, min_side_px: float, min_target_px: float) -> bool:
    """Kısa kenarı 8 dp ve üzeri olup uzun kenarı 1 px yuvarlama payıyla bile 48 dp'ye ulaşmayan öğeler."""
    return _short_side(element) >= min_side_px and _long_side(element) + ROUNDING_PX < min_target_px


def _is_large_parent(element: UIElement, app: str, min_target_px: float) -> bool:
    """Dokunuşu üstlenebilecek kadar büyük ve etkin bir üst öğe mi?"""
    return (
        element.clickable
        and element.enabled
        and not (element.scrollable or is_visual(element))
        and element.attributes.get("package", app) == app
        and _short_side(element) + ROUNDING_PX >= min_target_px
    )


class SmallTaps:
    """Koşuda görülen küçük hedefler: aynı ekranda en az iki kez küçük, hiç yeterince büyük görülmeyenler."""

    def __init__(self) -> None:
        self._watch = TapWatch()

    def observe(
        self, screen: ScreenState, dpi: int | None, screen_size: tuple[int, int] | None = None
    ) -> list[UIElement]:
        """İlk kez kesinleşen kümelerin öğeleri: ekran görüntüsü şimdi alınmalı. Yoğunluk bilinmiyorsa boş."""
        if not dpi or not screen.is_target_app or not screen.tree_available:
            return []
        target = _dp_to_px(MIN_TARGET_DP, dpi)
        small = small_taps(screen, dpi, screen_size)
        big = [e for e in screen.elements if e.clickable and _long_side(e) + ROUNDING_PX >= target]

        def size(element: UIElement) -> dict[str, Any]:
            box = element.bounds
            return {
                "width_dp": round((box.x2 - box.x1) * BASELINE_DPI / dpi),
                "height_dp": round((box.y2 - box.y1) * BASELINE_DPI / dpi),
            }

        return self._watch.record(screen, small, big, size)

    def summary(self) -> dict[str, Any] | None:
        return self._watch.summary()
