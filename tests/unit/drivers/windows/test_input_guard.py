"""(W9, ADR 0047 §3) Fare eylemi yalnız noktadaki pencere hedef sürece aitse gönderilir.

İlk gerçek uygulama turunda küçültülmüş pencerenin öğesine (-32000 koordinatları) tıklama gönderildi; tıklama
masaüstü köşesine düştü. Bu testler `point_on_target` denetimini ve eylemlerin ona uyduğunu sınar."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest

from aegis.core.clock import FakeClock
from aegis.core.config import WindowsSection
from aegis.core.models import Action, ActionType, Bounds, ElementType, Locator, ScreenState, UIElement
from aegis.drivers.windows import input as input_mod
from aegis.drivers.windows.types import WindowInfo


def _pencere(
    hwnd: int, pid: int, cls: str = "Window", children: tuple[tuple[str, int], ...] = ()
) -> WindowInfo:
    return WindowInfo(
        hwnd=hwnd,
        pid=pid,
        process_name="app.exe",
        title="",
        class_name=cls,
        rect=(0, 0, 100, 100),
        visible=True,
        child_classes=children,
    )


@pytest.fixture
def masaustu(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Nokta → pencere, pencere → pid, pencere → kök haritası."""
    durum: dict[str, Any] = {"at": {}, "pid": {}, "root": {}, "info": {}}
    win32 = input_mod.win32
    monkeypatch.setattr(win32, "window_at", lambda x, y: durum["at"].get((x, y), 0))
    monkeypatch.setattr(win32, "window_pid", lambda h: durum["pid"].get(h, 0))
    monkeypatch.setattr(win32, "top_level", lambda h: durum["root"].get(h, h))
    monkeypatch.setattr(win32, "window_info", lambda h: durum["info"].get(h))
    return durum


def test_point_owned_by_target_pid(masaustu: dict[str, Any]) -> None:
    from aegis.drivers.windows.input import _point_on_target_impl as denetim

    masaustu["at"][(5, 5)] = 100
    masaustu["pid"][100] = 11
    assert denetim(5, 5, {11}) is True


def test_point_outside_screen_or_on_other_app_is_refused(masaustu: dict[str, Any]) -> None:
    from aegis.drivers.windows.input import _point_on_target_impl as denetim

    assert denetim(-31155, -31992, {11}) is False  # ekran dışı: WindowFromPoint 0
    masaustu["at"][(5, 5)] = 200  # bildirim / tarayıcı penceresi
    masaustu["pid"][200] = 99
    masaustu["info"][200] = _pencere(200, 99, "Windows.UI.Core.CoreWindow")
    assert denetim(5, 5, {11}) is False


def test_child_of_other_process_inside_target_window_is_allowed(masaustu: dict[str, Any]) -> None:
    """WebView2 içeriği başka süreçtedir ama hedefin üst düzey penceresinde barınır."""
    from aegis.drivers.windows.input import _point_on_target_impl as denetim

    masaustu["at"][(5, 5)] = 300
    masaustu["pid"][300] = 77  # msedgewebview2.exe
    masaustu["root"][300] = 100
    masaustu["info"][100] = _pencere(100, 11)
    assert denetim(5, 5, {11}) is True


def test_uwp_frame_with_target_core_window_is_allowed(masaustu: dict[str, Any]) -> None:
    from aegis.drivers.windows.input import _point_on_target_impl as denetim

    masaustu["at"][(5, 5)] = 400  # ApplicationFrameHost başlık çubuğu
    masaustu["pid"][400] = 55
    masaustu["info"][400] = _pencere(400, 55, "ApplicationFrameWindow", (("Windows.UI.Core.CoreWindow", 11),))
    assert denetim(5, 5, {11}) is True


class _Proc:
    def pids(self) -> set[int]:
        return {11}

    def windows(self) -> list[WindowInfo]:
        return []


class _Uia:
    def set_value(self, *args: Any) -> None:
        return None

    def element_at(self, *args: Any) -> None:
        return None


def _ekran(bounds: Bounds) -> ScreenState:
    locator = Locator(content_desc="Yardım", class_name="Button", structural_path="6", bounds=bounds)
    element = UIElement(element_id="b", element_type=ElementType.BUTTON, bounds=bounds, locator=locator)
    return ScreenState(
        screen_hash="s:1",
        abstraction_level=1,
        foreground_app="app.exe",
        window_name="form",
        is_target_app=True,
        elements=(element,),
        captured_at=0,
    )


@pytest.mark.parametrize(
    ("tur", "params"),
    [
        (ActionType.TAP, {}),
        (ActionType.LONG_PRESS, {}),
        (ActionType.RAPID_TAP, {"count": 3}),
        (ActionType.INPUT_TEXT, {}),
        (ActionType.SCROLL, {}),
        (ActionType.SWIPE, {"x1": 1, "y1": 1, "x2": 2, "y2": 2}),
    ],
)
def test_pointer_actions_refuse_when_point_is_not_target(
    monkeypatch: pytest.MonkeyPatch, tur: ActionType, params: dict[str, Any]
) -> None:
    gonderilen: list[Any] = []
    monkeypatch.setattr(input_mod, "point_on_target", lambda x, y, pids: False)
    monkeypatch.setattr(input_mod.win32, "foreground_window", lambda: 1)
    monkeypatch.setattr(input_mod.win32, "window_info", lambda h: _pencere(h, 11))
    monkeypatch.setattr(input_mod.win32, "raise_window", lambda h: None)
    for ad in ("mouse_click", "mouse_wheel", "mouse_drag", "send_key_events"):
        monkeypatch.setattr(input_mod.win32, ad, lambda *a, **k: gonderilen.append(a))
    performer = input_mod.WinInputPerformer(_Proc(), _Uia(), WindowsSection(), FakeClock())
    ekran = _ekran(Bounds(x1=-31155, y1=-31992, x2=-31121, y2=-31958))
    action = Action(
        action_id="a",
        type=tur,
        target=ekran.elements[0].locator,
        params=params,
        payload="x" if tur is ActionType.INPUT_TEXT else None,
        origin="explorer",
    )
    result = performer.perform(action, ekran)
    assert gonderilen == []
    assert result.error_code == input_mod.OUTSIDE_TARGET


@pytest.mark.parametrize(
    ("on_plan_pid", "nokta", "yukselir"),
    [(11, 15, True), (99, 15, False), (11, 5000, False)],
    ids=["ortulu", "on-plan-baska-uygulama", "nokta-pencere-disinda"],
)
def test_covered_target_window_is_raised_once(
    monkeypatch: pytest.MonkeyPatch, on_plan_pid: int, nokta: int, yukselir: bool
) -> None:
    """(W9b) Ön plandaki hedefi başka uygulama örtüyorsa yalnız hedef pencere üste alınır, sonra tıklanır."""
    yukselen: list[int] = []
    tiklamalar: list[Any] = []
    pencere = replace(_pencere(1, on_plan_pid), rect=(0, 0, 100, 100))
    monkeypatch.setattr(input_mod, "point_on_target", lambda x, y, pids: bool(yukselen))
    monkeypatch.setattr(input_mod.win32, "foreground_window", lambda: 1)
    monkeypatch.setattr(input_mod.win32, "window_info", lambda h: pencere)
    monkeypatch.setattr(input_mod.win32, "raise_window", yukselen.append)
    monkeypatch.setattr(input_mod.win32, "mouse_click", lambda *a: tiklamalar.append(a))
    performer = input_mod.WinInputPerformer(_Proc(), _Uia(), WindowsSection(), FakeClock())
    ekran = _ekran(Bounds(x1=nokta - 5, y1=10, x2=nokta + 5, y2=20))
    action = Action(action_id="a", type=ActionType.TAP, target=ekran.elements[0].locator, origin="explorer")
    result = performer.perform(action, ekran)
    assert result.ok is yukselir
    assert yukselen == ([1] if yukselir else [])
    assert len(tiklamalar) == int(yukselir)


def test_offscreen_button_is_refused_and_window_is_fitted(monkeypatch: pytest.MonkeyPatch) -> None:
    """(W10) Büyüyen pencerenin düğmesi ekranın altında kaldı; tıklama görev çubuğuna düşüp Arama'yı açtı."""
    cagrilar: list[Any] = []
    monkeypatch.setattr(input_mod, "point_on_target", lambda x, y, pids: False)
    monkeypatch.setattr(input_mod.win32, "on_monitor", lambda x, y: y < 768)
    monkeypatch.setattr(input_mod.win32, "foreground_window", lambda: 1)
    monkeypatch.setattr(
        input_mod.win32, "window_info", lambda h: replace(_pencere(h, 11), rect=(154, 109, 1198, 873))
    )
    monkeypatch.setattr(input_mod.win32, "raise_window", lambda h: cagrilar.append(("raise", h)))
    monkeypatch.setattr(
        input_mod.win32, "fit_to_work_area", lambda h: bool(cagrilar.append(("fit", h))) or True
    )
    monkeypatch.setattr(input_mod.win32, "mouse_click", lambda *a: cagrilar.append(("click", a)))
    performer = input_mod.WinInputPerformer(_Proc(), _Uia(), WindowsSection(), FakeClock())
    ekran = _ekran(Bounds(x1=184, y1=800, x2=269, y2=835))
    action = Action(action_id="a", type=ActionType.TAP, target=ekran.elements[0].locator, origin="explorer")
    result = performer.perform(action, ekran)
    assert result.error_code == input_mod.OUTSIDE_TARGET
    assert cagrilar == [("fit", 1)]


def test_rapid_tap_stops_when_point_leaves_target(monkeypatch: pytest.MonkeyPatch) -> None:
    """Hızlı tıklamada her tıklamadan önce yeniden denetlenir (araya bir pencere girerse durur)."""
    cevaplar = iter([True, True, False, True])
    tiklamalar: list[Any] = []
    monkeypatch.setattr(input_mod, "point_on_target", lambda x, y, pids: next(cevaplar))
    monkeypatch.setattr(input_mod.win32, "foreground_window", lambda: 1)
    monkeypatch.setattr(input_mod.win32, "window_info", lambda h: _pencere(h, 11))
    monkeypatch.setattr(input_mod.win32, "mouse_click", lambda *a: tiklamalar.append(a))
    performer = input_mod.WinInputPerformer(_Proc(), _Uia(), WindowsSection(), FakeClock())
    ekran = _ekran(Bounds(x1=10, y1=10, x2=20, y2=20))
    action = Action(
        action_id="a",
        type=ActionType.RAPID_TAP,
        target=ekran.elements[0].locator,
        params={"count": 5, "interval_ms": 0},
        origin="explorer",
    )
    result = performer.perform(action, ekran)
    assert result.ok
    assert result.achieved["count"] == 1
    assert len(tiklamalar) == 1


def test_visible_center_clips_overflowing_element_to_target_window() -> None:
    from aegis.drivers.windows.input import _visible_center

    pencere = Bounds(x1=0, y1=0, x2=1024, y2=768)
    assert _visible_center(Bounds(x1=377, y1=170, x2=34811, y2=196), pencere) == (700, 183)
    assert _visible_center(Bounds(x1=10, y1=10, x2=20, y2=20), pencere) == (15, 15)
    # Pencereyle kesişmeyen (ör. açılır liste) öğe kendi merkezini korur; karar sahiplik denetiminindir.
    assert _visible_center(Bounds(x1=-31155, y1=-31992, x2=-31121, y2=-31958), pencere) == (-31138, -31975)
    assert _visible_center(Bounds(x1=10, y1=10, x2=20, y2=20), None) == (15, 15)
