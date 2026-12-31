"""48 dp altındaki dokunulabilir öğelerin tespiti için birim sınamaları."""

from __future__ import annotations

from typing import Any

import pytest

from aegis.core.models import Bounds, ElementType, Locator, ScreenState, UIElement
from aegis.engine.small_taps import small_taps

VIEWPORT = Bounds(x1=0, y1=0, x2=1080, y2=2400)
APP = "com.example.app"
DEFAULT_BOUNDS = Bounds(x1=40, y1=100, x2=70, y2=130)  # 30x30 px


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


@pytest.mark.parametrize(
    ("dpi", "width", "height", "reported"),
    [
        # 160 dpi: her iki kenar da 48 px'ten küçük olmalı; 1 px payla 47 px sınırda kalır.
        pytest.param(160, 46, 46, True, id="dpi160-square-46px-small"),
        pytest.param(160, 46, 47, False, id="dpi160-46x47-not-small"),
        pytest.param(160, 47, 46, False, id="dpi160-47x46-not-small"),
        pytest.param(160, 46, 8, True, id="dpi160-46x8-small"),
        pytest.param(160, 46, 7, False, id="dpi160-46x7-line"),
        pytest.param(160, 400, 30, False, id="dpi160-wide-row-not-small"),
        pytest.param(160, 30, 400, False, id="dpi160-tall-column-not-small"),
        pytest.param(160, 47, 47, False, id="dpi160-square-47px-rounding-ok"),
        pytest.param(160, 48, 48, False, id="dpi160-exact-48px-ok"),
        # 420 dpi: 48 dp = 126 px; 1 px yuvarlama payıyla 125 px yeterli, 124 px küçük.
        pytest.param(420, 124, 124, True, id="dpi420-square-124px-small"),
        pytest.param(420, 124, 300, False, id="dpi420-narrow-124px-not-small"),
        pytest.param(420, 300, 124, False, id="dpi420-short-124px-not-small"),
        pytest.param(420, 125, 125, False, id="dpi420-square-125px-rounding-ok"),
        pytest.param(420, 126, 126, False, id="dpi420-exact-126px-ok"),
        # 440 dpi: 48 dp = 132 px; 1 px yuvarlama payıyla 131 px yeterli, 130 px küçük.
        pytest.param(440, 130, 130, True, id="dpi440-square-130px-small"),
        pytest.param(440, 130, 300, False, id="dpi440-narrow-130px-not-small"),
        pytest.param(440, 300, 130, False, id="dpi440-short-130px-not-small"),
        pytest.param(440, 131, 131, False, id="dpi440-square-131px-rounding-ok"),
        pytest.param(440, 132, 132, False, id="dpi440-exact-132px-ok"),
    ],
)
def test_48dp_threshold_with_rounding_tolerance(
    dpi: int,
    width: int,
    height: int,
    reported: bool,
) -> None:
    """160, 420 ve 440 dpi için 48 dp sınırının iki yanı ve 1 px yuvarlama payı."""
    button = _elem(bounds=Bounds(x1=40, y1=100, x2=40 + width, y2=100 + height))
    expected = [button] if reported else []
    assert small_taps(_screen(button), dpi=dpi) == expected


@pytest.mark.parametrize(
    ("dpi", "width", "height", "reported"),
    [
        # 160 dpi: 8 dp = 8 px.
        pytest.param(160, 7, 30, False, id="dpi160-width-7px-ignored"),
        pytest.param(160, 30, 7, False, id="dpi160-height-7px-ignored"),
        pytest.param(160, 0, 0, False, id="dpi160-zero-size-ignored"),
        pytest.param(160, 8, 30, True, id="dpi160-width-8px-reported"),
        pytest.param(160, 30, 8, True, id="dpi160-height-8px-reported"),
        # 420 dpi: 8 dp = 21 px.
        pytest.param(420, 20, 60, False, id="dpi420-width-20px-ignored"),
        pytest.param(420, 21, 60, True, id="dpi420-width-21px-reported"),
        # 440 dpi: 8 dp = 22 px.
        pytest.param(440, 21, 60, False, id="dpi440-width-21px-ignored"),
        pytest.param(440, 22, 60, True, id="dpi440-width-22px-reported"),
    ],
)
def test_minimum_8dp_short_side_threshold(
    dpi: int,
    width: int,
    height: int,
    reported: bool,
) -> None:
    """Kısa kenarı 8 dp'den küçük çizgi ya da gizli öğeler elenir; 8 dp ve üzeri bildirilir."""
    button = _elem(bounds=Bounds(x1=40, y1=100, x2=40 + width, y2=100 + height))
    expected = [button] if reported else []
    assert small_taps(_screen(button), dpi=dpi) == expected


@pytest.mark.parametrize(
    ("dpi", "reported"),
    [
        pytest.param(-160, False, id="negative-dpi"),
        pytest.param(-1, False, id="minus-one-dpi"),
        pytest.param(0, False, id="zero-dpi"),
        pytest.param(160, True, id="positive-dpi"),
    ],
)
def test_non_positive_dpi_returns_empty(dpi: int, reported: bool) -> None:
    """dpi <= 0 iken boş liste döner; pozitif dpi'de küçük öğe bildirilir."""
    button = _elem()
    expected = [button] if reported else []
    assert small_taps(_screen(button), dpi=dpi) == expected


@pytest.mark.parametrize(
    ("is_target_app", "tree_available", "reported"),
    [
        pytest.param(True, True, True, id="target-with-tree"),
        pytest.param(False, True, False, id="not-target-app"),
        pytest.param(True, False, False, id="tree-unavailable"),
        pytest.param(False, False, False, id="neither"),
    ],
)
def test_screen_target_and_tree_requirements(
    is_target_app: bool,
    tree_available: bool,
    reported: bool,
) -> None:
    """Yalnız hedef uygulamanın ağacı okunabilen ekranları incelenir."""
    button = _elem()
    screen = _screen(button, is_target_app=is_target_app, tree_available=tree_available)
    expected = [button] if reported else []
    assert small_taps(screen, dpi=160) == expected


@pytest.mark.parametrize(
    ("attributes", "reported"),
    [
        pytest.param({"package": APP}, True, id="target-package"),
        pytest.param({}, True, id="default-package"),
        pytest.param({"package": "com.android.systemui"}, False, id="foreign-package"),
    ],
)
def test_package_ownership_filtering(attributes: dict[str, Any], reported: bool) -> None:
    """Başka pakete ait öğe bildirilmez; hedef pakete ait öğe bildirilir."""
    button = _elem(attributes=attributes)
    expected = [button] if reported else []
    assert small_taps(_screen(button), dpi=160) == expected


@pytest.mark.parametrize(
    ("clickable", "enabled", "editable", "scrollable", "checkable", "reported"),
    [
        pytest.param(True, True, False, False, False, True, id="clickable-enabled-button"),
        pytest.param(True, True, False, False, True, False, id="small-checkable-excluded"),
        pytest.param(False, True, False, False, False, False, id="not-clickable"),
        pytest.param(True, False, False, False, False, False, id="disabled"),
        pytest.param(True, True, True, False, False, False, id="editable"),
        pytest.param(True, True, False, True, False, False, id="scrollable"),
    ],
)
def test_element_state_and_role_flags(
    clickable: bool,
    enabled: bool,
    editable: bool,
    scrollable: bool,
    checkable: bool,
    reported: bool,
) -> None:
    """Etkin dokunulabilir öğeler sayılır; pasif, düzenlenebilir, kaydırılan ve dokunulmayanlar elenir."""
    element = _elem(
        clickable=clickable,
        enabled=enabled,
        editable=editable,
        scrollable=scrollable,
        checkable=checkable,
    )
    expected = [element] if reported else []
    assert small_taps(_screen(element), dpi=160) == expected


def test_checkable_small_target_is_excluded_but_plain_target_is_reported() -> None:
    """30x30 px onay kutusu elenir; aynı boyuttaki sıradan hedef bildirilir."""
    checkable = _elem(checkable=True)
    plain = _elem(path="0/2")

    assert small_taps(_screen(checkable), dpi=160) == []
    assert small_taps(_screen(plain), dpi=160) == [plain]


def test_large_checkable_parent_absorbs_small_child() -> None:
    """Yeterince büyük onay kutusu üst öğe, içindeki küçük hedefi kapsar."""
    parent = _elem(
        path="0/1",
        bounds=Bounds(x1=20, y1=100, x2=80, y2=160),
        checkable=True,
    )
    child = _elem(path="0/1/0")

    assert small_taps(_screen(parent, child), dpi=160) == []


@pytest.mark.parametrize(
    ("element_type", "class_name", "reported"),
    [
        pytest.param(ElementType.TEXT, "android.widget.TextView", False, id="inline-text-excluded"),
        pytest.param(ElementType.BUTTON, "android.widget.Button", True, id="button-reported"),
        pytest.param(ElementType.IMAGE, "android.widget.ImageView", True, id="image-reported"),
        pytest.param(ElementType.CHECKBOX, "android.widget.CheckBox", False, id="checkbox-excluded"),
    ],
)
def test_inline_text_element_exception(
    element_type: ElementType,
    class_name: str,
    reported: bool,
) -> None:
    """ElementType.TEXT metin içi bağlantı istisnası olarak sayılmaz; diğer türler sayılır."""
    bounds = Bounds(x1=40, y1=100, x2=70, y2=130) if element_type is ElementType.CHECKBOX else DEFAULT_BOUNDS
    element = _elem(
        element_type=element_type,
        class_name=class_name,
        text="Bağlantı",
        bounds=bounds,
        checkable=element_type is ElementType.CHECKBOX,
    )
    expected = [element] if reported else []
    assert small_taps(_screen(element), dpi=160) == expected


@pytest.mark.parametrize(
    ("path", "reported"),
    [
        pytest.param("0/2/0/1", False, id="inside-webview"),
        pytest.param("0/20", True, id="prefix-trap-sibling"),
        pytest.param("0/3", True, id="outside-webview"),
    ],
)
def test_webview_content_is_excluded(path: str, reported: bool) -> None:
    """WebView içindeki küçük öğe sayılmaz; dışındaki ve önek tuzağındaki kardeş sayılır."""
    webview = _elem(
        path="0/2",
        element_type=ElementType.WEBVIEW,
        class_name="android.webkit.WebView",
        clickable=False,
        bounds=Bounds(x1=0, y1=100, x2=1080, y2=2000),
    )
    button = _elem(path=path, bounds=Bounds(x1=40, y1=200, x2=70, y2=230))
    expected = [button] if reported else []
    assert small_taps(_screen(webview, button), dpi=160) == expected


@pytest.mark.parametrize(
    ("bounds", "reported"),
    [
        pytest.param(Bounds(x1=40, y1=0, x2=70, y2=30), False, id="touching-top"),
        pytest.param(Bounds(x1=40, y1=1, x2=70, y2=31), True, id="inside-top"),
        pytest.param(Bounds(x1=40, y1=2370, x2=70, y2=2400), False, id="touching-bottom"),
        pytest.param(Bounds(x1=40, y1=2369, x2=70, y2=2399), True, id="inside-bottom"),
    ],
)
def test_screen_edge_clipping(bounds: Bounds, reported: bool) -> None:
    """Ekranın üst ya da alt kenarında kırpılmış küçük öğe sayılmaz; 1 px içerideki sayılır."""
    button = _elem(bounds=bounds)
    expected = [button] if reported else []
    assert small_taps(_screen(button), dpi=160) == expected


@pytest.mark.parametrize(
    ("landscape", "screen_size", "bounds", "reported"),
    [
        pytest.param(
            False,
            (1080, 2400),
            Bounds(x1=40, y1=2370, x2=70, y2=2400),
            False,
            id="portrait-edge",
        ),
        pytest.param(
            False,
            (1080, 2400),
            Bounds(x1=40, y1=2369, x2=70, y2=2399),
            True,
            id="portrait-inside",
        ),
        pytest.param(
            True,
            (1080, 2400),
            Bounds(x1=40, y1=1050, x2=70, y2=1080),
            False,
            id="landscape-edge",
        ),
        pytest.param(
            True,
            (1080, 2400),
            Bounds(x1=40, y1=1049, x2=70, y2=1079),
            True,
            id="landscape-inside",
        ),
        pytest.param(
            False,
            None,
            Bounds(x1=40, y1=2370, x2=70, y2=2400),
            True,
            id="no-size-no-bottom-clip",
        ),
    ],
)
def test_bottom_clipping_without_viewport_uses_screen_size(
    landscape: bool,
    screen_size: tuple[int, int] | None,
    bounds: Bounds,
    reported: bool,
) -> None:
    """viewport=None iken screen_size ve yön alt kenar kırpmasını belirler."""
    elements: list[UIElement] = []
    if landscape:
        elements.append(
            _elem(
                path="0/0",
                element_type=ElementType.CONTAINER,
                class_name="android.view.ViewGroup",
                clickable=False,
                bounds=Bounds(x1=0, y1=0, x2=1200, y2=100),
            )
        )
    button = _elem(path="0/1", bounds=bounds)
    elements.append(button)
    screen = _screen(*elements, viewport=None)
    expected = [button] if reported else []
    assert small_taps(screen, dpi=160, screen_size=screen_size) == expected


@pytest.mark.parametrize(
    ("path", "bounds", "reported"),
    [
        pytest.param("0/2/0", Bounds(x1=200, y1=200, x2=230, y2=230), False, id="touching-top"),
        pytest.param("0/2/0", Bounds(x1=200, y1=1770, x2=230, y2=1800), False, id="touching-bottom"),
        pytest.param("0/2/0", Bounds(x1=100, y1=400, x2=130, y2=430), False, id="touching-left-only"),
        pytest.param("0/2/0", Bounds(x1=870, y1=400, x2=900, y2=430), False, id="touching-right-only"),
        pytest.param("0/2/0", Bounds(x1=200, y1=201, x2=230, y2=231), True, id="inside-clear"),
        pytest.param("0/2/0", Bounds(x1=100, y1=400, x2=900, y2=430), False, id="full-width-short-row"),
        pytest.param("0/3", Bounds(x1=200, y1=200, x2=230, y2=230), True, id="outside-scroller"),
    ],
)
def test_scrollable_container_edge_clipping(path: str, bounds: Bounds, reported: bool) -> None:
    """Kaydırılan kap kenarında kırpılmış öğe sayılmaz; içerdeki ve dışındaki küçük öğe sayılır."""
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
    assert small_taps(_screen(scroller, button), dpi=160) == expected


@pytest.mark.parametrize(
    ("parent_bounds", "parent_clickable", "parent_enabled", "child_path", "expect_parent", "expect_child"),
    [
        pytest.param(
            Bounds(x1=20, y1=100, x2=520, y2=200),
            True,
            True,
            "0/1/0",
            False,
            False,
            id="large-clickable-parent-absorbs-child",
        ),
        pytest.param(
            Bounds(x1=20, y1=100, x2=67, y2=147),
            True,
            True,
            "0/1/0/2",
            False,
            False,
            id="rounding-ok-parent-absorbs-deep-child",
        ),
        pytest.param(
            Bounds(x1=20, y1=100, x2=520, y2=200),
            True,
            True,
            "0/10",
            False,
            True,
            id="prefix-trap-0-1-vs-0-10",
        ),
        pytest.param(
            Bounds(x1=20, y1=100, x2=520, y2=200),
            False,
            True,
            "0/1/0",
            False,
            True,
            id="non-clickable-large-parent-does-not-absorb",
        ),
        pytest.param(
            Bounds(x1=20, y1=100, x2=520, y2=200),
            True,
            False,
            "0/1/0",
            False,
            True,
            id="disabled-large-parent-does-not-absorb",
        ),
        pytest.param(
            Bounds(x1=20, y1=100, x2=60, y2=140),
            True,
            True,
            "0/1/0",
            True,
            True,
            id="small-clickable-parent-does-not-absorb",
        ),
    ],
)
def test_clickable_large_ancestor_rule(
    parent_bounds: Bounds,
    parent_clickable: bool,
    parent_enabled: bool,
    child_path: str,
    expect_parent: bool,
    expect_child: bool,
) -> None:
    """Dokunulabilir ve yeterince büyük üst öğe altındaki küçük öğe sayılmaz; '0/1' ile '0/10' karışmaz."""
    parent = _elem(
        path="0/1",
        element_type=ElementType.CONTAINER,
        class_name="android.widget.LinearLayout",
        clickable=parent_clickable,
        enabled=parent_enabled,
        bounds=parent_bounds,
    )
    child = _elem(path=child_path, bounds=Bounds(x1=30, y1=110, x2=54, y2=134))
    expected: list[UIElement] = []
    if expect_parent:
        expected.append(parent)
    if expect_child:
        expected.append(child)
    assert small_taps(_screen(parent, child), dpi=160) == expected


def test_grid_requires_at_least_28_equal_sized_views() -> None:
    """28 eş boylu View ızgara sayılır; 27 öğe bildirilir."""

    def cells(count: int) -> list[UIElement]:
        return [
            _elem(
                path=f"0/{index}",
                class_name="android.view.View",
                bounds=Bounds(
                    x1=100 + (index % 7) * 45,
                    y1=300 + (index // 7) * 50,
                    x2=135 + (index % 7) * 45,
                    y2=340 + (index // 7) * 50,
                ),
            )
            for index in range(count)
        ]

    twenty_seven = cells(27)
    twenty_eight = cells(28)
    assert small_taps(_screen(*twenty_seven), dpi=160) == twenty_seven
    assert small_taps(_screen(*twenty_eight), dpi=160) == []


@pytest.mark.parametrize(
    ("variant_width", "variant_height", "reported"),
    [
        pytest.param(37, 42, False, id="both-dimensions-within-slack"),
        pytest.param(38, 40, True, id="width-outside-slack"),
        pytest.param(35, 43, True, id="height-outside-slack"),
    ],
)
def test_grid_size_slack_requires_both_dimensions_to_match(
    variant_width: int,
    variant_height: int,
    reported: bool,
) -> None:
    """2 px pay içinde eş sayılan hücrelerle 28 eşleşme gerekir."""
    cells = [
        _elem(
            path=f"0/{index}",
            class_name="android.view.View",
            bounds=Bounds(
                x1=100 + (index % 7) * 45,
                y1=300 + (index // 7) * 50,
                x2=135 + (index % 7) * 45,
                y2=340 + (index // 7) * 50,
            ),
        )
        for index in range(27)
    ]
    variant = _elem(
        path="0/27",
        class_name="android.view.View",
        bounds=Bounds(x1=100, y1=500, x2=100 + variant_width, y2=500 + variant_height),
    )
    all_cells = [*cells, variant]
    expected = [] if not reported else all_cells
    assert small_taps(_screen(*all_cells), dpi=160) == expected


def test_different_class_28th_element_is_reported_with_grid() -> None:
    """Başka sınıftaki 28. hedef ızgaraya dahil edilmez."""
    cells = [
        _elem(
            path=f"0/{index}",
            class_name="android.view.View",
            bounds=Bounds(
                x1=100 + (index % 7) * 45,
                y1=300 + (index // 7) * 50,
                x2=135 + (index % 7) * 45,
                y2=340 + (index // 7) * 50,
            ),
        )
        for index in range(27)
    ]
    button = _elem(
        path="0/27",
        class_name="android.widget.Button",
        bounds=Bounds(x1=500, y1=500, x2=535, y2=540),
    )
    assert small_taps(_screen(*cells, button), dpi=160) == [*cells, button]


def test_disabled_grid_cells_still_suppress_touchable_cell() -> None:
    """Seçilemeyen hücreler de 28 sayısına girer."""
    cells = [
        _elem(
            path=f"0/{index}",
            class_name="android.view.View",
            clickable=index == 27,
            enabled=index == 27,
            bounds=Bounds(
                x1=100 + (index % 7) * 45,
                y1=300 + (index // 7) * 50,
                x2=135 + (index % 7) * 45,
                y2=340 + (index // 7) * 50,
            ),
        )
        for index in range(28)
    ]
    assert small_taps(_screen(*cells), dpi=160) == []


def test_image_button_next_to_grid_is_reported() -> None:
    """İzgaranın yanındaki farklı boyutlu ImageButton bildirilir."""
    cells = [
        _elem(
            path=f"0/{index}",
            class_name="android.view.View",
            bounds=Bounds(
                x1=100 + (index % 7) * 45,
                y1=300 + (index // 7) * 50,
                x2=135 + (index % 7) * 45,
                y2=340 + (index // 7) * 50,
            ),
        )
        for index in range(28)
    ]
    image_button = _elem(
        path="0/28",
        bounds=Bounds(x1=500, y1=600, x2=530, y2=630),
    )
    assert small_taps(_screen(*cells, image_button), dpi=160) == [image_button]


@pytest.mark.parametrize(
    ("resource_id", "reported"),
    [
        pytest.param("com.x:id/search_close_btn", False, id="library-search-close"),
        pytest.param("com.x:id/search_close_btn2", True, id="search-close-suffix"),
        pytest.param("com.x:id/close_btn", True, id="unrelated-close-id"),
    ],
)
def test_only_search_close_button_id_is_excluded(resource_id: str, reported: bool) -> None:
    """Yalnızca search_close_btn kaynak kimliği elenir."""
    image = _elem(
        element_type=ElementType.IMAGE,
        class_name="android.widget.ImageView",
        resource_id=resource_id,
        bounds=Bounds(x1=100, y1=300, x2=140, y2=346),
    )
    expected = [image] if reported else []
    assert small_taps(_screen(image), dpi=160) == expected


@pytest.mark.parametrize(
    ("bounds", "reported"),
    [
        pytest.param(Bounds(x1=1050, y1=300, x2=1080, y2=343), False, id="right-edge-43px"),
        pytest.param(Bounds(x1=1049, y1=300, x2=1079, y2=343), True, id="near-right-edge"),
        pytest.param(Bounds(x1=0, y1=300, x2=30, y2=343), False, id="left-edge-43px"),
        pytest.param(Bounds(x1=0, y1=300, x2=30, y2=330), True, id="left-edge-30px"),
    ],
)
def test_viewport_side_edge_exclusion_depends_on_height(
    bounds: Bounds,
    reported: bool,
) -> None:
    """Yan kenara değen eninden uzun hedef elenir; diğer küçük hedefler sayılır."""
    image = _elem(element_type=ElementType.IMAGE, class_name="android.widget.ImageView", bounds=bounds)
    expected = [image] if reported else []
    assert small_taps(_screen(image), dpi=160) == expected


@pytest.mark.parametrize(
    ("bounds", "reported"),
    [
        pytest.param(Bounds(x1=2370, y1=100, x2=2400, y2=143), False, id="landscape-natural-right"),
        pytest.param(Bounds(x1=1050, y1=100, x2=1080, y2=143), True, id="screen-width-edge"),
    ],
)
def test_side_edge_without_viewport_uses_natural_screen_size(
    bounds: Bounds,
    reported: bool,
) -> None:
    """viewport=None iken yatay yöndeki doğal ekran boyutu yan kenarı belirler."""
    image = _elem(element_type=ElementType.IMAGE, class_name="android.widget.ImageView", bounds=bounds)
    landscape_marker = _elem(
        path="0/2",
        element_type=ElementType.CONTAINER,
        class_name="android.view.ViewGroup",
        clickable=False,
        bounds=Bounds(x1=0, y1=0, x2=2400, y2=100),
    )
    expected = [image] if reported else []
    assert (
        small_taps(_screen(image, landscape_marker, viewport=None), dpi=160, screen_size=(1080, 2400))
        == expected
    )
