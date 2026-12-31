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
    viewport: Bounds | None = VIEWPORT,
) -> ScreenState:
    """Varsayılan 1080x2400 görünüm alanıyla ScreenState üretir."""
    return ScreenState(
        screen_hash=screen_hash,
        abstraction_level=1,
        foreground_app=foreground_app,
        window_name=window_name,
        is_target_app=is_target_app,
        elements=elements,
        tree_available=tree_available,
        captured_at=0.0,
        viewport=viewport,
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
        pytest.param(Bounds(x1=100, y1=100, x2=123, y2=200), False, id="width-23px"),
        pytest.param(Bounds(x1=100, y1=100, x2=200, y2=123), False, id="height-23px"),
        pytest.param(Bounds(x1=100, y1=100, x2=124, y2=200), True, id="width-24px"),
        pytest.param(Bounds(x1=100, y1=100, x2=124, y2=124), True, id="square-24px"),
    ],
)
def test_minimum_short_side_threshold(bounds: Bounds, reported: bool) -> None:
    """Kısa kenarı 23 px olan elenir, 24 px olan bildirilir."""
    button = _elem(bounds=bounds)
    expected = [button] if reported else []
    assert unnamed_taps(_screen(button)) == expected


@pytest.mark.parametrize(
    ("bounds", "reported"),
    [
        # 1080x2400 = 2_592_000 px²; dörtte biri 648_000 px² (540x1200).
        # y1=100 ile üst kenardan uzak tutulur; yalnızca alan eşiği sınanır.
        pytest.param(Bounds(x1=0, y1=100, x2=540, y2=1300), False, id="exact-quarter"),
        pytest.param(Bounds(x1=0, y1=100, x2=540, y2=1299), True, id="just-under-quarter"),
    ],
)
def test_maximum_screen_coverage_threshold(bounds: Bounds, reported: bool) -> None:
    """Ekranın dörtte birini kaplayan elenir, biraz küçüğü bildirilir."""
    button = _elem(bounds=bounds)
    expected = [button] if reported else []
    assert unnamed_taps(_screen(button)) == expected


def test_empty_clickable_text_view_is_not_reported() -> None:
    """Boş metinli dokunulabilir TextView (ElementType.TEXT) bildirilmez."""
    label = _elem(
        element_type=ElementType.TEXT,
        class_name="android.widget.TextView",
        text="",
        clickable=True,
    )
    assert unnamed_taps(_screen(label)) == []


@pytest.mark.parametrize(
    ("bounds", "reported"),
    [
        pytest.param(Bounds(x1=40, y1=0, x2=140, y2=100), False, id="touching-top"),
        pytest.param(Bounds(x1=40, y1=1, x2=140, y2=101), True, id="inside-top"),
        pytest.param(Bounds(x1=40, y1=2300, x2=140, y2=2400), False, id="touching-bottom"),
        pytest.param(Bounds(x1=40, y1=2299, x2=140, y2=2399), True, id="inside-bottom"),
    ],
)
def test_screen_edge_clipping(bounds: Bounds, reported: bool) -> None:
    """Ekranın üst ya da alt kenarına değen öğe bildirilmez; 1 px içerideki bildirilir."""
    button = _elem(bounds=bounds)
    expected = [button] if reported else []
    assert unnamed_taps(_screen(button)) == expected


def test_bottom_edge_without_viewport_uses_screen_size_and_orientation() -> None:
    """viewport=None iken screen_size ve yön alt kenarı belirler; ikisi de yoksa denetlenmez."""
    size = (1080, 2400)

    # Dikey yön: alt kenar 2400.
    portrait_edge = _elem(bounds=Bounds(x1=40, y1=2300, x2=140, y2=2400))
    portrait_inside = _elem(bounds=Bounds(x1=40, y1=2299, x2=140, y2=2399))
    assert unnamed_taps(_screen(portrait_edge, viewport=None), screen_size=size) == []
    assert unnamed_taps(_screen(portrait_inside, viewport=None), screen_size=size) == [portrait_inside]

    # Yatay yön: bir öğenin x2'si 1080'i geçince alt kenar 1080 olur.
    wide = _elem(
        path="0/0",
        element_type=ElementType.CONTAINER,
        class_name="android.view.ViewGroup",
        clickable=False,
        bounds=Bounds(x1=0, y1=0, x2=1200, y2=100),
    )
    landscape_edge = _elem(path="0/1", bounds=Bounds(x1=40, y1=980, x2=140, y2=1080))
    landscape_inside = _elem(path="0/1", bounds=Bounds(x1=40, y1=979, x2=140, y2=1079))
    assert unnamed_taps(_screen(wide, landscape_edge, viewport=None), screen_size=size) == []
    assert unnamed_taps(_screen(wide, landscape_inside, viewport=None), screen_size=size) == [
        landscape_inside
    ]

    # viewport ve screen_size yoksa alt kenar denetlenmez.
    assert unnamed_taps(_screen(portrait_edge, viewport=None), screen_size=None) == [portrait_edge]


@pytest.mark.parametrize(
    ("path", "bounds", "reported"),
    [
        pytest.param("0/2/0", Bounds(x1=200, y1=200, x2=400, y2=300), False, id="touching-top"),
        pytest.param("0/2/0", Bounds(x1=200, y1=1700, x2=400, y2=1800), False, id="touching-bottom"),
        pytest.param("0/2/0", Bounds(x1=200, y1=201, x2=400, y2=301), True, id="inside-clear"),
        pytest.param("0/2/0", Bounds(x1=100, y1=400, x2=300, y2=500), False, id="touching-left-only"),
        pytest.param("0/2/0", Bounds(x1=700, y1=400, x2=900, y2=500), False, id="touching-right-only"),
        pytest.param("0/2/0", Bounds(x1=100, y1=400, x2=900, y2=500), True, id="full-width-row"),
        pytest.param("0/3", Bounds(x1=200, y1=200, x2=400, y2=300), True, id="outside-list"),
    ],
)
def test_scrollable_container_edge_clipping(path: str, bounds: Bounds, reported: bool) -> None:
    """Kaydırılan kap kenarına değen düğme elenir; tam genişlikte satır ve dışındaki düğme bildirilir."""
    scroller = _elem(
        path="0/2",
        element_type=ElementType.LIST,
        class_name="androidx.recyclerview.widget.RecyclerView",
        clickable=False,
        scrollable=True,
        bounds=Bounds(x1=100, y1=200, x2=900, y2=1800),
    )
    button = _elem(path=path, bounds=bounds)
    expected = [button] if reported else []
    assert unnamed_taps(_screen(scroller, button)) == expected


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
            "count": 1,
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


def test_tracker_groups_idless_buttons_in_same_container() -> None:
    """Kimliksiz, aynı kap ve sınıftaki 12 düğme tek küme (count=12) olur."""
    buttons = tuple(
        _elem(
            path=f"0/1/{i}",
            resource_id=None,
            class_name="android.widget.ImageButton",
            bounds=Bounds(
                x1=40 + (i % 4) * 120,
                y1=100 + (i // 4) * 120,
                x2=120 + (i % 4) * 120,
                y2=180 + (i // 4) * 120,
            ),
        )
        for i in range(12)
    )
    screen = _screen(*buttons, screen_hash="h_pad")
    tracker = UnnamedTaps()

    tracker.observe(screen)
    tracker.observe(screen)

    summary = tracker.summary()
    assert summary is not None
    assert summary["total"] == 1
    assert len(summary["items"]) == 1
    assert summary["items"][0]["count"] == 12


def test_tracker_separates_different_containers_and_resource_ids() -> None:
    """Farklı kaptaki kimliksiz düğmeler ve farklı resource_id'li düğmeler ayrı kümedir."""
    first_box = _elem(path="0/1/0", resource_id=None, bounds=Bounds(x1=40, y1=100, x2=120, y2=180))
    other_box = _elem(path="0/2/0", resource_id=None, bounds=Bounds(x1=40, y1=220, x2=120, y2=300))
    screen_containers = _screen(first_box, other_box, screen_hash="h_containers")
    container_tracker = UnnamedTaps()
    container_tracker.observe(screen_containers)
    container_tracker.observe(screen_containers)

    container_summary = container_tracker.summary()
    assert container_summary is not None
    assert container_summary["total"] == 2
    assert [item["count"] for item in container_summary["items"]] == [1, 1]

    btn_a = _elem(
        path="0/1/0",
        resource_id="com.example.app:id/btn_a",
        bounds=Bounds(x1=40, y1=100, x2=120, y2=180),
    )
    btn_b = _elem(
        path="0/1/1",
        resource_id="com.example.app:id/btn_b",
        bounds=Bounds(x1=160, y1=100, x2=240, y2=180),
    )
    screen_ids = _screen(btn_a, btn_b, screen_hash="h_ids")
    id_tracker = UnnamedTaps()
    id_tracker.observe(screen_ids)
    id_tracker.observe(screen_ids)

    id_summary = id_tracker.summary()
    assert id_summary is not None
    assert id_summary["total"] == 2
    assert [item["count"] for item in id_summary["items"]] == [1, 1]


def test_observe_returns_confirmed_elements_once_and_skips_named() -> None:
    """observe() ilk görülmede [], ikincide kesinleşeni, üçüncüde yine [] döner; adlı öğe dönmez."""
    button = _elem(path="0/1", resource_id="com.example.app:id/btn_only_once")
    screen = _screen(button, screen_hash="h_once")
    tracker = UnnamedTaps()

    assert tracker.observe(screen) == []
    assert tracker.observe(screen) == [button]
    assert tracker.observe(screen) == []

    # Önceden adıyla görülen öğe sonraki adsız gözlemlerde kesinleşmiş olarak dönmez.
    named_btn = _elem(path="0/2", resource_id="com.example.app:id/btn_named", content_desc="Tamam")
    unnamed_btn = _elem(path="0/2", resource_id="com.example.app:id/btn_named")
    named_tracker = UnnamedTaps()
    assert named_tracker.observe(_screen(named_btn, screen_hash="h_named")) == []
    assert named_tracker.observe(_screen(unnamed_btn, screen_hash="h_named")) == []
    assert named_tracker.observe(_screen(unnamed_btn, screen_hash="h_named")) == []


@pytest.mark.parametrize(
    ("width", "height", "reported"),
    [
        pytest.param(47, 47, False, id="below-short-side"),
        pytest.param(48, 48, True, id="minimum-square"),
        pytest.param(200, 100, True, id="maximum-ratio"),
        pytest.param(201, 100, False, id="over-maximum-ratio"),
        pytest.param(100, 200, True, id="maximum-ratio-tall"),
        pytest.param(100, 201, False, id="over-maximum-ratio-tall"),
    ],
)
def test_generic_view_squeezed_size_threshold(
    width: int,
    height: int,
    reported: bool,
) -> None:
    """Kimliksiz View kısa kenar ve oran eşiğini sağlamalıdır."""
    button = _elem(
        class_name="android.view.View",
        bounds=Bounds(x1=100, y1=100, x2=100 + width, y2=100 + height),
    )
    assert unnamed_taps(_screen(button)) == ([button] if reported else [])


@pytest.mark.parametrize(
    ("class_name", "resource_id"),
    [
        pytest.param("android.widget.ImageButton", None, id="idless-image-button"),
        pytest.param("android.widget.ImageView", None, id="idless-image-view"),
        pytest.param("android.widget.Button", "app:id/button", id="identified-button"),
    ],
)
@pytest.mark.parametrize(
    ("width", "height"),
    [pytest.param(201, 100, id="wide"), pytest.param(47, 47, id="small")],
)
def test_named_class_exemptions_report_squeezed_sizes(
    class_name: str,
    resource_id: str | None,
    width: int,
    height: int,
) -> None:
    """Resim öğeleri ve kimlikli Button sıkışık boyutta da bildirilir."""
    button = _elem(
        class_name=class_name,
        resource_id=resource_id,
        bounds=Bounds(x1=100, y1=100, x2=100 + width, y2=100 + height),
    )
    assert unnamed_taps(_screen(button)) == [button]


@pytest.mark.parametrize(
    ("class_name", "resource_id"),
    [
        pytest.param("android.widget.Button", None, id="idless-compose-button"),
        pytest.param("android.widget.LinearLayout", "app:id/layout", id="identified-layout"),
        pytest.param("android.view.View", "app:id/view", id="identified-view"),
    ],
)
def test_other_classes_skip_overwide_squeezed_size(class_name: str, resource_id: str | None) -> None:
    """İstisna olmayan öğeler iki kat oranını aşınca bildirilmez."""
    button = _elem(
        class_name=class_name,
        resource_id=resource_id,
        bounds=Bounds(x1=100, y1=100, x2=301, y2=200),
    )
    assert unnamed_taps(_screen(button)) == []


@pytest.mark.parametrize(
    ("width", "reported"),
    [pytest.param(201, False, id="over-maximum-ratio"), pytest.param(200, True, id="maximum-ratio")],
)
def test_generic_view_size_threshold_on_landscape_screen(width: int, reported: bool) -> None:
    """Viewport yokken ekran yönü screen_size ile belirlenir."""
    orientation_marker = _elem(
        path="0/0",
        class_name="android.view.View",
        clickable=False,
        bounds=Bounds(x1=2300, y1=100, x2=2400, y2=200),
    )
    button = _elem(
        path="0/1",
        class_name="android.view.View",
        bounds=Bounds(x1=100, y1=300, x2=100 + width, y2=400),
    )
    screen = _screen(orientation_marker, button, viewport=None)
    assert unnamed_taps(screen, screen_size=(1080, 2400)) == ([button] if reported else [])


def test_tracker_does_not_confirm_generic_view_overwide_twice() -> None:
    """Aşırı geniş kimliksiz View iki gözlemde de bildirilmez."""
    button = _elem(
        class_name="android.view.View",
        bounds=Bounds(x1=100, y1=100, x2=301, y2=200),
    )
    screen = _screen(button, screen_hash="h_overwide")
    tracker = UnnamedTaps()

    assert tracker.observe(screen) == []
    assert tracker.observe(screen) == []
    assert tracker.summary() is None


@pytest.mark.parametrize(
    ("bounds", "reported"),
    [
        pytest.param(Bounds(x1=987, y1=1126, x2=1080, y2=1273), False, id="right-edge"),
        pytest.param(Bounds(x1=986, y1=1126, x2=1079, y2=1273), True, id="inside-right-edge"),
        pytest.param(Bounds(x1=0, y1=1126, x2=93, y2=1273), False, id="left-edge"),
        pytest.param(Bounds(x1=1, y1=1126, x2=94, y2=1273), True, id="inside-left-edge"),
        pytest.param(Bounds(x1=0, y1=1137, x2=126, y2=1263), True, id="left-square-edge"),
        pytest.param(Bounds(x1=954, y1=1137, x2=1080, y2=1263), True, id="right-square-edge"),
        pytest.param(Bounds(x1=0, y1=1153, x2=147, y2=1246), True, id="left-wide-edge"),
        pytest.param(Bounds(x1=933, y1=1153, x2=1080, y2=1246), True, id="right-wide-edge"),
    ],
)
def test_generic_view_side_edge_clipping(bounds: Bounds, reported: bool) -> None:
    """Adsız View'in kenarda duran uzun kutusu kırpılmış sayılır."""
    button = _elem(class_name="android.view.View", bounds=bounds)
    assert unnamed_taps(_screen(button)) == ([button] if reported else [])


@pytest.mark.parametrize(
    ("class_name", "resource_id", "reported"),
    [
        pytest.param("android.widget.ImageButton", None, True, id="idless-image-button"),
        pytest.param("android.widget.ImageView", None, True, id="idless-image-view"),
        pytest.param("android.widget.Button", "app:id/button", True, id="identified-button"),
        pytest.param("android.widget.Button", None, False, id="idless-button"),
    ],
)
def test_named_class_exemptions_at_side_edge(
    class_name: str,
    resource_id: str | None,
    reported: bool,
) -> None:
    """Resim öğeleri ve kimlikli Button yan kenarda kırpılmış sayılmaz."""
    button = _elem(
        class_name=class_name,
        resource_id=resource_id,
        bounds=Bounds(x1=987, y1=1126, x2=1080, y2=1273),
    )
    assert unnamed_taps(_screen(button)) == ([button] if reported else [])


@pytest.mark.parametrize(
    ("landscape", "x2", "reported"),
    [
        pytest.param(False, 1080, False, id="portrait-right-edge"),
        pytest.param(True, 1080, True, id="landscape-portrait-width"),
        pytest.param(True, 2400, False, id="landscape-right-edge"),
    ],
)
def test_side_edge_clipping_without_viewport(
    landscape: bool,
    x2: int,
    reported: bool,
) -> None:
    """Viewport yokken yan kenar screen_size ve ekran yönünden bulunur."""
    elements: tuple[UIElement, ...] = ()
    if landscape:
        marker = _elem(
            path="0/0",
            element_type=ElementType.CONTAINER,
            class_name="android.view.ViewGroup",
            clickable=False,
            bounds=Bounds(x1=2200, y1=100, x2=2400, y2=200),
        )
        elements = (marker,)
    button = _elem(
        path="0/1" if landscape else "0/0",
        class_name="android.view.View",
        bounds=Bounds(
            x1=x2 - 93,
            y1=426 if landscape else 1126,
            x2=x2,
            y2=573 if landscape else 1273,
        ),
    )
    assert unnamed_taps(_screen(*elements, button, viewport=None), screen_size=(1080, 2400)) == (
        [button] if reported else []
    )


@pytest.mark.parametrize(
    ("x1", "x2", "reported"),
    [
        pytest.param(0, 93, False, id="left-edge"),
        pytest.param(987, 1080, True, id="right-edge"),
    ],
)
def test_side_edge_clipping_without_viewport_or_screen_size(
    x1: int,
    x2: int,
    reported: bool,
) -> None:
    """Viewport ve boyut yokken yalnız sol kenar kesilme kabul edilir."""
    button = _elem(
        class_name="android.view.View",
        bounds=Bounds(x1=x1, y1=1126, x2=x2, y2=1273),
    )
    assert unnamed_taps(_screen(button, viewport=None), screen_size=None) == ([button] if reported else [])


@pytest.mark.parametrize(
    ("x1", "x2"),
    [
        pytest.param(100, 193, id="left-edge"),
        pytest.param(807, 900, id="right-edge"),
    ],
)
def test_side_edge_clipping_uses_viewport_edges(x1: int, x2: int) -> None:
    """Viewport'in yan kenarına değen uzun adsız View bildirilmez."""
    viewport = Bounds(x1=100, y1=0, x2=900, y2=2400)
    button = _elem(
        class_name="android.view.View",
        bounds=Bounds(x1=x1, y1=1126, x2=x2, y2=1273),
    )
    assert unnamed_taps(_screen(button, viewport=viewport)) == []


@pytest.mark.parametrize(
    ("x1", "x2", "reported"),
    [
        pytest.param(0, 93, False, id="left-edge"),
        pytest.param(1, 94, True, id="inside-left-edge"),
    ],
)
def test_left_edge_clipping_without_viewport_uses_screen_size(
    x1: int,
    x2: int,
    reported: bool,
) -> None:
    """Viewport yokken sol kenar screen_size ile belirlenir."""
    button = _elem(
        class_name="android.view.View",
        bounds=Bounds(x1=x1, y1=1126, x2=x2, y2=1273),
    )
    assert unnamed_taps(_screen(button, viewport=None), screen_size=(1080, 2400)) == (
        [button] if reported else []
    )
