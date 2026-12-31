"""SmallTaps izleyici sınıfının koşu içi biriktirme ve kümeleme sınamaları (ADR 0097)."""

from __future__ import annotations

from typing import Any

import pytest

from aegis.core.models import Bounds, ElementType, Locator, ScreenState, UIElement
from aegis.engine.small_taps import SmallTaps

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


def test_observe_returns_element_only_on_second_sighting() -> None:
    """İlk görülmede boş liste, ikincide kesinleşen öğe, üçüncüde yine boş liste döner."""
    button = _elem(path="0/1", resource_id="com.example.app:id/btn_small")
    screen = _screen(button, screen_hash="h_once")
    watch = SmallTaps()

    assert watch.observe(screen, dpi=160) == []
    assert watch.summary() is None
    assert watch.observe(screen, dpi=160) == [button]
    assert watch.observe(screen, dpi=160) == []

    summary = watch.summary()
    assert summary is not None
    assert summary["total"] == 1
    assert len(summary["items"]) == 1


@pytest.mark.parametrize(
    "dpi",
    [
        pytest.param(None, id="dpi-none"),
        pytest.param(0, id="dpi-zero"),
    ],
)
def test_missing_or_zero_dpi_returns_empty_and_no_summary(dpi: int | None) -> None:
    """Yoğunluk None ya da 0 iken gözlem hep boş liste ve özet None döner."""
    button = _elem(path="0/1", resource_id="com.example.app:id/btn_small")
    screen = _screen(button, screen_hash="h_nodpi")
    watch = SmallTaps()

    assert watch.observe(screen, dpi=dpi) == []
    assert watch.observe(screen, dpi=dpi) == []
    assert watch.observe(screen, dpi=dpi) == []
    assert watch.summary() is None


def test_width_dp_and_height_dp_are_rounded_correctly() -> None:
    """width_dp ve height_dp alanları yoğunluğa göre doğru yuvarlanır (420 dpi'de 63 px = 24 dp)."""
    button = _elem(
        path="0/1",
        resource_id="com.example.app:id/btn_icon",
        class_name="android.widget.ImageButton",
        bounds=Bounds(x1=40, y1=100, x2=103, y2=170),  # 63x70 px -> 24x27 dp @ 420 dpi
    )
    screen = _screen(button, screen_hash="h_round", window_name=".DetailActivity")
    watch = SmallTaps()

    watch.observe(screen, dpi=420)
    watch.observe(screen, dpi=420)

    summary = watch.summary()
    assert summary is not None
    assert summary["total"] == 1
    assert summary["items"] == [
        {
            "window_name": ".DetailActivity",
            "resource_id": "com.example.app:id/btn_icon",
            "class_name": "android.widget.ImageButton",
            "bounds": {"x1": 40, "y1": 100, "x2": 103, "y2": 170},
            "width_dp": 24,
            "height_dp": 27,
            "count": 1,
        }
    ]


@pytest.mark.parametrize(
    ("large_first", "large_side"),
    [
        pytest.param(True, 48, id="large-before-small"),
        pytest.param(False, 48, id="large-after-small"),
        pytest.param(False, 47, id="rounding-tolerance-large-drops-small"),
    ],
)
def test_element_seen_large_once_on_same_screen_is_dropped(
    large_first: bool,
    large_side: int,
) -> None:
    """Aynı ekranda bir kez yeterince büyük görülen öğe düşer ve özet None olur."""
    small_btn = _elem(
        path="0/1",
        resource_id="com.example.app:id/action",
        bounds=Bounds(x1=40, y1=100, x2=70, y2=130),
    )
    large_btn = _elem(
        path="0/1",
        resource_id="com.example.app:id/action",
        bounds=Bounds(x1=40, y1=100, x2=40 + large_side, y2=100 + large_side),
    )
    small_screen = _screen(small_btn, screen_hash="h_same")
    large_screen = _screen(large_btn, screen_hash="h_same")
    watch = SmallTaps()

    if large_first:
        assert watch.observe(large_screen, dpi=160) == []
        assert watch.observe(small_screen, dpi=160) == []
        assert watch.observe(small_screen, dpi=160) == []
    else:
        assert watch.observe(small_screen, dpi=160) == []
        assert watch.observe(small_screen, dpi=160) == [small_btn]
        assert watch.observe(large_screen, dpi=160) == []

    assert watch.summary() is None


def test_small_taps_drops_element_seen_twice_small_and_once_wide() -> None:
    """İki küçük ve bir geniş görünüm, aynı ekrandaki öğeyi özetten düşürür."""
    small_btn = _elem(
        path="0/1",
        resource_id="com.example.app:id/action",
        bounds=Bounds(x1=40, y1=100, x2=70, y2=130),
    )
    wide_btn = _elem(
        path="0/1",
        resource_id="com.example.app:id/action",
        bounds=Bounds(x1=40, y1=100, x2=100, y2=130),
    )
    watch = SmallTaps()

    assert watch.observe(_screen(small_btn, screen_hash="h_mixed"), dpi=160) == []
    assert watch.observe(_screen(small_btn, screen_hash="h_mixed"), dpi=160) == [small_btn]
    assert watch.observe(_screen(wide_btn, screen_hash="h_mixed"), dpi=160) == []
    assert watch.summary() is None


def test_edge_clipped_sighting_is_not_treated_as_large_and_does_not_drop_element() -> None:
    """Kenarda kırpılmış küçük görülme 'büyük' sayılmaz ve öğeyi düşürmez."""
    small_btn = _elem(
        path="0/1",
        resource_id="com.example.app:id/star",
        bounds=Bounds(x1=40, y1=100, x2=64, y2=124),  # 24x24 px @ 160 dpi
    )
    top_clipped = _elem(
        path="0/1",
        resource_id="com.example.app:id/star",
        bounds=Bounds(x1=40, y1=0, x2=64, y2=24),
    )
    bottom_clipped = _elem(
        path="0/1",
        resource_id="com.example.app:id/star",
        bounds=Bounds(x1=40, y1=2376, x2=64, y2=2400),
    )
    watch = SmallTaps()

    assert watch.observe(_screen(top_clipped, screen_hash="h_clip"), dpi=160) == []
    assert watch.observe(_screen(small_btn, screen_hash="h_clip"), dpi=160) == []
    assert watch.observe(_screen(top_clipped, screen_hash="h_clip"), dpi=160) == []
    assert watch.observe(_screen(small_btn, screen_hash="h_clip"), dpi=160) == [small_btn]
    assert (
        watch.observe(
            _screen(bottom_clipped, screen_hash="h_clip", viewport=None),
            dpi=160,
            screen_size=(1080, 2400),
        )
        == []
    )

    summary = watch.summary()
    assert summary is not None
    assert summary["total"] == 1
    assert summary["items"][0]["resource_id"] == "com.example.app:id/star"


def test_scrollable_clipped_sighting_does_not_drop_element() -> None:
    """Kaydırılan kap kenarında kırpılmış görülme öğeyi büyük sayıp düşürmez."""
    scroller = _elem(
        path="0/2",
        element_type=ElementType.LIST,
        class_name="androidx.recyclerview.widget.RecyclerView",
        clickable=False,
        scrollable=True,
        bounds=Bounds(x1=100, y1=200, x2=900, y2=1800),
    )
    clear_btn = _elem(
        path="0/2/0",
        resource_id="com.example.app:id/row_icon",
        bounds=Bounds(x1=200, y1=300, x2=224, y2=324),
    )
    clipped_btn = _elem(
        path="0/2/0",
        resource_id="com.example.app:id/row_icon",
        bounds=Bounds(x1=200, y1=200, x2=224, y2=224),
    )
    watch = SmallTaps()

    assert watch.observe(_screen(scroller, clear_btn, screen_hash="h_list"), dpi=160) == []
    assert watch.observe(_screen(scroller, clipped_btn, screen_hash="h_list"), dpi=160) == []
    assert watch.observe(_screen(scroller, clear_btn, screen_hash="h_list"), dpi=160) == [clear_btn]
    assert watch.observe(_screen(scroller, clipped_btn, screen_hash="h_list"), dpi=160) == []

    summary = watch.summary()
    assert summary is not None
    assert summary["total"] == 1


def test_groups_twelve_idless_small_elements_in_same_container() -> None:
    """Aynı kaptaki kimliksiz 12 küçük öğe tek kümede toplanır ve count 12 olur."""
    buttons = tuple(
        _elem(
            path=f"0/1/{i}",
            resource_id=None,
            class_name="android.widget.ImageButton",
            bounds=Bounds(
                x1=40 + (i % 4) * 80,
                y1=100 + (i // 4) * 80,
                x2=70 + (i % 4) * 80,
                y2=130 + (i // 4) * 80,
            ),
        )
        for i in range(12)
    )
    screen = _screen(*buttons, screen_hash="h_pad")
    watch = SmallTaps()

    assert watch.observe(screen, dpi=160) == []
    assert watch.observe(screen, dpi=160) == list(buttons)
    assert watch.observe(screen, dpi=160) == []

    summary = watch.summary()
    assert summary is not None
    assert summary["total"] == 1
    assert len(summary["items"]) == 1
    assert summary["items"][0]["count"] == 12


def test_caps_reported_items_at_twenty_while_preserving_total() -> None:
    """25 farklı resource_id'li küçük öğede total 25, öğe listesi en çok 20 olur."""
    buttons = tuple(
        _elem(
            path=f"0/{i}",
            resource_id=f"com.example.app:id/btn_{i:02d}",
            bounds=Bounds(x1=20, y1=40 + i * 50, x2=50, y2=70 + i * 50),
        )
        for i in range(25)
    )
    screen = _screen(*buttons, screen_hash="h_many")
    watch = SmallTaps()

    watch.observe(screen, dpi=160)
    watch.observe(screen, dpi=160)

    summary = watch.summary()
    assert summary is not None
    assert summary["total"] == 25
    assert len(summary["items"]) == 20


@pytest.mark.parametrize(
    ("is_target_app", "tree_available"),
    [
        pytest.param(False, True, id="not-target-app"),
        pytest.param(True, False, id="tree-unavailable"),
        pytest.param(False, False, id="neither"),
    ],
)
def test_non_target_and_treeless_screens_are_ignored(
    is_target_app: bool,
    tree_available: bool,
) -> None:
    """Hedef dışı ekran ve ağaçsız ekran yok sayılır, özet None kalır."""
    button = _elem(path="0/1", resource_id="com.example.app:id/btn_small")
    screen = _screen(
        button,
        screen_hash="h_skip",
        is_target_app=is_target_app,
        tree_available=tree_available,
    )
    watch = SmallTaps()

    assert watch.observe(screen, dpi=160) == []
    assert watch.observe(screen, dpi=160) == []
    assert watch.summary() is None


def test_width_dp_rounds_up_when_fraction_is_above_half() -> None:
    """420 dpi'de 70 px = 26,67 dp: genişlik 27 yazılır, 26'ya kesilmez."""
    watch = SmallTaps()
    screen = _screen(_elem(bounds=Bounds(x1=40, y1=100, x2=110, y2=163)))
    watch.observe(screen, dpi=420)
    watch.observe(screen, dpi=420)
    summary = watch.summary()
    assert summary is not None
    assert (summary["items"][0]["width_dp"], summary["items"][0]["height_dp"]) == (27, 24)
