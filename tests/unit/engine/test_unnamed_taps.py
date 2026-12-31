"""Adı olmayan dokunulabilir öğelerin tespiti ve koşu içi biriktirme sınamaları (ADR 0094)."""

from __future__ import annotations

from typing import Any

import pytest

from aegis.core.models import Bounds, ElementType, Locator, ScreenState, UIElement
from aegis.engine.unnamed_taps import UnnamedTaps, unnamed_taps

VIEWPORT = Bounds(x1=0, y1=0, x2=1080, y2=2400)
APP = "com.example.app"
DEFAULT_BOUNDS = Bounds(x1=40, y1=100, x2=140, y2=200)


def _elem(
    *,
    path: str = "0/1",
    bounds: Bounds = DEFAULT_BOUNDS,
    element_type: ElementType = ElementType.BUTTON,
    class_name: str = "android.widget.ImageButton",
    resource_id: str | None = None,
    text: str = "",
    content_desc: str = "",
    hint: str = "",
    clickable: bool = True,
    enabled: bool = True,
    editable: bool = False,
    checkable: bool = False,
    scrollable: bool = False,
    attributes: dict[str, Any] | None = None,
) -> UIElement:
    """Sınama için tek bir UIElement üretir."""
    return UIElement(
        element_id=f"el:{path}",
        element_type=element_type,
        text=text,
        content_desc=content_desc,
        hint=hint,
        bounds=bounds,
        clickable=clickable,
        enabled=enabled,
        editable=editable,
        checkable=checkable,
        scrollable=scrollable,
        locator=Locator(
            resource_id=resource_id,
            content_desc=content_desc or None,
            text=text or None,
            class_name=class_name,
            structural_path=path,
            bounds=bounds,
        ),
        attributes=dict(attributes) if attributes is not None else {},
    )


def _screen(
    *elements: UIElement,
    screen_hash: str = "s1",
    window_name: str = ".MainActivity",
    foreground_app: str = APP,
    is_target_app: bool = True,
    tree_available: bool = True,
) -> ScreenState:
    """1080x2400 görünüm alanıyla ScreenState üretir."""
    return ScreenState(
        screen_hash=screen_hash,
        abstraction_level=1,
        foreground_app=foreground_app,
        window_name=window_name,
        is_target_app=is_target_app,
        elements=elements,
        tree_available=tree_available,
        captured_at=0.0,
        viewport=VIEWPORT,
    )


def test_unnamed_clickable_image_button_is_reported() -> None:
    """Adsız ve dokunulabilir ImageButton bildirilir."""
    button = _elem(class_name="android.widget.ImageButton", resource_id="com.example.app:id/close")
    assert unnamed_taps(_screen(button)) == [button]


@pytest.mark.parametrize(
    ("text", "content_desc", "hint", "reported"),
    [
        pytest.param("Kaydet", "", "", False, id="text"),
        pytest.param("", "Kapat", "", False, id="content-desc"),
        pytest.param("", "", "Ara", False, id="hint"),
        pytest.param("   ", "", "", True, id="whitespace-text"),
        pytest.param("", "\t\n ", "", True, id="whitespace-content-desc"),
        pytest.param("", "", "  ", True, id="whitespace-hint"),
    ],
)
def test_own_name_fields_and_whitespace(
    text: str,
    content_desc: str,
    hint: str,
    reported: bool,
) -> None:
    """Dolu ad alanları düğmeyi eler; yalnız boşluk ad sayılmaz."""
    button = _elem(text=text, content_desc=content_desc, hint=hint)
    expected = [button] if reported else []
    assert unnamed_taps(_screen(button)) == expected


def test_row_named_by_child_structural_path_is_not_reported() -> None:
    """Alt öğesinde yazı bulunan satır (path '<üst>/0') bildirilmez."""
    row = _elem(path="0/1", bounds=Bounds(x1=0, y1=100, x2=500, y2=200))
    # Sınırları dışarı koyarak elenmenin yalnız structural_path ilişkisinden geldiğini doğrularız.
    child = _elem(
        path="0/1/0",
        text="Ayarlar",
        clickable=False,
        element_type=ElementType.TEXT,
        class_name="android.widget.TextView",
        bounds=Bounds(x1=600, y1=120, x2=800, y2=180),
    )
    assert unnamed_taps(_screen(row, child)) == []


def test_structural_path_prefix_trap_still_reports_button() -> None:
    """Üst '0/1' ile kardeş '0/10' önek benzerliğinden dolayı eşleşmez."""
    button = _elem(path="0/1", bounds=Bounds(x1=40, y1=100, x2=140, y2=200))
    other = _elem(
        path="0/10",
        text="Başka",
        clickable=False,
        element_type=ElementType.TEXT,
        class_name="android.widget.TextView",
        bounds=Bounds(x1=300, y1=100, x2=500, y2=200),
    )
    assert unnamed_taps(_screen(button, other)) == [button]


@pytest.mark.parametrize(
    ("label_bounds", "reported"),
    [
        pytest.param(Bounds(x1=120, y1=220, x2=280, y2=280), False, id="inside-bounds"),
        pytest.param(Bounds(x1=320, y1=220, x2=480, y2=280), True, id="outside-bounds"),
    ],
)
def test_named_sibling_bounds_containment(label_bounds: Bounds, reported: bool) -> None:
    """Yazılı kardeş öğe düğme sınırları içindeyse bildirmez; dışındaysa bildirir."""
    button = _elem(path="0/1", bounds=Bounds(x1=100, y1=200, x2=300, y2=300))
    sibling = _elem(
        path="0/2",
        text="Gönder",
        clickable=False,
        element_type=ElementType.TEXT,
        class_name="android.widget.TextView",
        bounds=label_bounds,
    )
    expected = [button] if reported else []
    assert unnamed_taps(_screen(button, sibling)) == expected


@pytest.mark.parametrize(
    ("clickable", "enabled", "editable", "checkable", "scrollable"),
    [
        pytest.param(True, True, True, False, False, id="editable"),
        pytest.param(True, True, False, True, False, id="checkable"),
        pytest.param(True, True, False, False, True, id="scrollable"),
        pytest.param(True, False, False, False, False, id="disabled"),
        pytest.param(False, True, False, False, False, id="not-clickable"),
    ],
)
def test_non_button_or_inactive_elements_are_skipped(
    clickable: bool,
    enabled: bool,
    editable: bool,
    checkable: bool,
    scrollable: bool,
) -> None:
    """Düzenlenebilir, işaretlenebilir, kaydırılabilir, pasif ya da dokunulmayan öğeler elenir."""
    element = _elem(
        clickable=clickable,
        enabled=enabled,
        editable=editable,
        checkable=checkable,
        scrollable=scrollable,
    )
    assert unnamed_taps(_screen(element)) == []


@pytest.mark.parametrize(
    ("bounds", "reported"),
    [
        pytest.param(Bounds(x1=100, y1=100, x2=115, y2=200), False, id="width-15px"),
        pytest.param(Bounds(x1=100, y1=100, x2=200, y2=115), False, id="height-15px"),
        pytest.param(Bounds(x1=100, y1=100, x2=116, y2=200), True, id="width-16px"),
        pytest.param(Bounds(x1=100, y1=100, x2=116, y2=116), True, id="square-16px"),
    ],
)
def test_minimum_short_side_threshold(bounds: Bounds, reported: bool) -> None:
    """Kısa kenarı 15 px olan elenir, 16 px olan bildirilir."""
    button = _elem(bounds=bounds)
    expected = [button] if reported else []
    assert unnamed_taps(_screen(button)) == expected


@pytest.mark.parametrize(
    ("bounds", "reported"),
    [
        # 1080x2400 = 2_592_000 px²; dörtte biri 648_000 px² (540x1200).
        pytest.param(Bounds(x1=0, y1=0, x2=540, y2=1200), False, id="exact-quarter"),
        pytest.param(Bounds(x1=0, y1=0, x2=540, y2=1199), True, id="just-under-quarter"),
    ],
)
def test_maximum_screen_coverage_threshold(bounds: Bounds, reported: bool) -> None:
    """Ekranın dörtte birini kaplayan elenir, biraz küçüğü bildirilir."""
    button = _elem(bounds=bounds)
    expected = [button] if reported else []
    assert unnamed_taps(_screen(button)) == expected


def test_element_inside_webview_is_not_reported() -> None:
    """WebView içindeki dokunulabilir öğe bildirilmez; dışındaki bildirilir."""
    webview = _elem(
        path="0/2",
        element_type=ElementType.WEBVIEW,
        class_name="android.webkit.WebView",
        clickable=False,
        bounds=Bounds(x1=0, y1=100, x2=1080, y2=2000),
    )
    inside = _elem(path="0/2/0/1", bounds=Bounds(x1=40, y1=200, x2=140, y2=300))
    outside = _elem(path="0/3", bounds=Bounds(x1=40, y1=2100, x2=140, y2=2200))
    assert unnamed_taps(_screen(webview, inside, outside)) == [outside]


def test_element_from_other_package_is_not_reported() -> None:
    """Başka uygulamaya ait öğe bildirilmez."""
    foreign = _elem(path="0/1", attributes={"package": "com.android.systemui"})
    own = _elem(path="0/2", attributes={"package": APP})
    assert unnamed_taps(_screen(foreign, own)) == [own]


@pytest.mark.parametrize(
    ("is_target_app", "tree_available"),
    [
        pytest.param(False, True, id="not-target-app"),
        pytest.param(True, False, id="tree-unavailable"),
        pytest.param(False, False, id="neither"),
    ],
)
def test_non_target_or_treeless_screen_returns_empty(is_target_app: bool, tree_available: bool) -> None:
    """Hedef uygulama değilse ya da ağaç yoksa boş liste döner."""
    button = _elem()
    screen = _screen(button, is_target_app=is_target_app, tree_available=tree_available)
    assert unnamed_taps(screen) == []


def test_tracker_requires_two_sightings_and_reports_item_fields() -> None:
    """Tek görülmede None; iki görülmede total=1 ve öğe alanları eksiksiz döner."""
    button = _elem(
        path="0/1",
        resource_id="com.example.app:id/btn_close",
        class_name="android.widget.ImageButton",
        bounds=Bounds(x1=20, y1=40, x2=100, y2=120),
    )
    screen = _screen(button, screen_hash="h1", window_name=".DetailActivity")
    tracker = UnnamedTaps()

    tracker.observe(screen)
    assert tracker.summary() is None

    tracker.observe(screen)
    summary = tracker.summary()
    assert summary is not None
    assert summary["total"] == 1
    assert summary["items"] == [
        {
            "window_name": ".DetailActivity",
            "resource_id": "com.example.app:id/btn_close",
            "class_name": "android.widget.ImageButton",
            "bounds": {"x1": 20, "y1": 40, "x2": 100, "y2": 120},
        }
    ]


@pytest.mark.parametrize(
    "named_first",
    [
        pytest.param(True, id="named-before-unnamed"),
        pytest.param(False, id="named-after-unnamed"),
    ],
)
def test_tracker_drops_element_seen_named_on_same_screen(named_first: bool) -> None:
    """Aynı ekranda önce ya da sonra adıyla görülen öğe elenir."""
    unnamed_btn = _elem(path="0/1", resource_id="com.example.app:id/action")
    named_btn = _elem(path="0/1", resource_id="com.example.app:id/action", content_desc="Paylaş")
    unnamed_screen = _screen(unnamed_btn, screen_hash="h1")
    named_screen = _screen(named_btn, screen_hash="h1")
    tracker = UnnamedTaps()

    if named_first:
        tracker.observe(named_screen)
        tracker.observe(unnamed_screen)
        tracker.observe(unnamed_screen)
    else:
        tracker.observe(unnamed_screen)
        tracker.observe(unnamed_screen)
        tracker.observe(named_screen)

    assert tracker.summary() is None


def test_tracker_deduplicates_list_rows_sharing_resource_id() -> None:
    """Aynı resource_id'yi taşıyan üç liste satırı tek öğe sayılır."""
    rows = tuple(
        _elem(
            path=f"0/1/{i}",
            resource_id="com.example.app:id/row_more",
            bounds=Bounds(x1=900, y1=100 + i * 160, x2=1000, y2=200 + i * 160),
        )
        for i in range(3)
    )
    screen = _screen(*rows, screen_hash="h_list")
    tracker = UnnamedTaps()

    # İlk gözlemde üç satır bulunsa da tek görülme sayılır.
    tracker.observe(screen)
    assert tracker.summary() is None

    tracker.observe(screen)
    summary = tracker.summary()
    assert summary is not None
    assert summary["total"] == 1
    assert len(summary["items"]) == 1


def test_tracker_deduplicates_same_element_across_screen_hashes() -> None:
    """Aynı pencerede iki farklı screen_hash'te görülen aynı öğe tek sayılır."""
    button = _elem(path="0/1", resource_id="com.example.app:id/btn_menu")
    first = _screen(button, screen_hash="h1", window_name=".MainActivity")
    second = _screen(button, screen_hash="h2", window_name=".MainActivity")
    tracker = UnnamedTaps()

    for screen in (first, first, second, second):
        tracker.observe(screen)

    summary = tracker.summary()
    assert summary is not None
    assert summary["total"] == 1
    assert len(summary["items"]) == 1


def test_tracker_counts_same_element_separately_in_different_windows() -> None:
    """Aynı öğe farklı pencerelerde ayrı sayılır."""
    button = _elem(path="0/1", resource_id="com.example.app:id/btn_back")
    main_screen = _screen(button, screen_hash="h1", window_name=".MainActivity")
    settings_screen = _screen(button, screen_hash="h2", window_name=".SettingsActivity")
    tracker = UnnamedTaps()

    for screen in (main_screen, main_screen, settings_screen, settings_screen):
        tracker.observe(screen)

    summary = tracker.summary()
    assert summary is not None
    assert summary["total"] == 2
    assert {item["window_name"] for item in summary["items"]} == {".MainActivity", ".SettingsActivity"}


def test_tracker_caps_reported_items_at_twenty() -> None:
    """25 farklı adsız öğede total 25, items uzunluğu 20 olur."""
    buttons = tuple(
        _elem(
            path=f"0/{i}",
            resource_id=f"com.example.app:id/btn_{i:02d}",
            bounds=Bounds(x1=20, y1=40 + i * 80, x2=100, y2=100 + i * 80),
        )
        for i in range(25)
    )
    screen = _screen(*buttons, screen_hash="h_many")
    tracker = UnnamedTaps()

    tracker.observe(screen)
    tracker.observe(screen)

    summary = tracker.summary()
    assert summary is not None
    assert summary["total"] == 25
    assert len(summary["items"]) == 20
