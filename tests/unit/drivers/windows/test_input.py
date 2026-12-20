from __future__ import annotations

from aegis.core.clock import FakeClock
from aegis.core.config import WindowsSection
from aegis.core.models import Action, ActionType, Bounds, ElementType, Locator, ScreenState, UIElement
from aegis.drivers.windows.input import OUTSIDE_TARGET, TARGET_NOT_FOREGROUND, WinInputPerformer


class Proc:
    def pids(self):
        return {11}

    def windows(self):
        return []


class Uia:
    def set_value(self, *args):
        return None

    def element_at(self, *args):
        return None


def screen() -> ScreenState:
    bounds = Bounds(x1=10, y1=20, x2=30, y2=40)
    locator = Locator(resource_id="edit", class_name="Edit", structural_path="0", bounds=bounds)
    element = UIElement(
        element_id="edit", element_type=ElementType.INPUT, bounds=bounds, locator=locator, editable=True
    )
    return ScreenState(
        screen_hash="s:1",
        abstraction_level=1,
        foreground_app="app.exe",
        window_name="form",
        is_target_app=True,
        elements=(element,),
        captured_at=0,
    )


def test_foreign_window_blocks_input(monkeypatch):
    import aegis.drivers.windows.input as module

    monkeypatch.setattr(module.win32, "foreground_window", lambda: 2)
    monkeypatch.setattr(module.win32, "window_info", lambda hwnd: None)
    monkeypatch.setattr(module.win32, "mouse_click", lambda *args: (_ for _ in ()).throw(AssertionError()))
    performer = WinInputPerformer(Proc(), Uia(), WindowsSection(), FakeClock())
    action = Action(
        action_id="a", type=ActionType.TAP, target=screen().elements[0].locator, origin="explorer"
    )
    result = performer.perform(action, screen())
    assert result.error_code == TARGET_NOT_FOREGROUND


def test_back_on_foreign_window_only_activates_target(monkeypatch):
    import aegis.drivers.windows.input as module
    from aegis.drivers.windows.types import WindowInfo

    class TargetProc(Proc):
        def windows(self):
            return [WindowInfo(1, 11, "app.exe", "Form", "form", (0, 0, 100, 100))]

    foreground = {"hwnd": 2}
    foreign = WindowInfo(2, 22, "other.exe", "Other", "other", (0, 0, 100, 100))
    target = WindowInfo(1, 11, "app.exe", "Form", "form", (0, 0, 100, 100))
    monkeypatch.setattr(module.win32, "foreground_window", lambda: foreground["hwnd"])
    monkeypatch.setattr(module.win32, "window_info", lambda hwnd: target if hwnd == 1 else foreign)
    monkeypatch.setattr(module.win32, "activate", lambda hwnd: foreground.update(hwnd=hwnd) or True)
    monkeypatch.setattr(
        module.win32, "send_key_events", lambda *args: (_ for _ in ()).throw(AssertionError())
    )
    monkeypatch.setattr(module.win32, "post_close", lambda *args: (_ for _ in ()).throw(AssertionError()))
    monkeypatch.setattr(module.win32, "mouse_click", lambda *args: (_ for _ in ()).throw(AssertionError()))
    performer = WinInputPerformer(TargetProc(), Uia(), WindowsSection(), FakeClock())
    action = Action(action_id="a", type=ActionType.BACK, origin="explorer")
    result = performer.perform(action, screen().model_copy(update={"is_target_app": False}))
    assert result.ok
    assert result.achieved["method"] == "activate"
    assert foreground["hwnd"] == 1


def test_text_falls_back_to_unicode_keys_and_rapid_tap_reports_intervals(monkeypatch):
    import aegis.drivers.windows.input as module
    from aegis.drivers.windows.types import WindowInfo

    class TargetProc(Proc):
        def windows(self):
            return [WindowInfo(1, 11, "app.exe", "Form", "form", (0, 0, 100, 100))]

    monkeypatch.setattr(module.win32, "foreground_window", lambda: 1)
    monkeypatch.setattr(
        module.win32,
        "window_info",
        lambda hwnd: WindowInfo(hwnd, 11, "app.exe", "Form", "form", (0, 0, 100, 100)),
    )
    monkeypatch.setattr(module.win32, "mouse_click", lambda *args: None)
    events = []
    monkeypatch.setattr(module.win32, "send_key_events", lambda value: events.extend(value))
    performer = WinInputPerformer(TargetProc(), Uia(), WindowsSection(), FakeClock())
    current = screen()
    text = Action(
        action_id="text",
        type=ActionType.INPUT_TEXT,
        target=current.elements[0].locator,
        payload="İğü",
        origin="explorer",
    )
    result = performer.perform(text, current)
    assert result.ok
    assert result.achieved["method"] == "keys"
    assert events
    rapid = Action(
        action_id="rapid",
        type=ActionType.RAPID_TAP,
        target=current.elements[0].locator,
        params={"count": 3, "interval_ms": 0},
        origin="explorer",
    )
    result = performer.perform(rapid, current)
    assert result.ok
    assert result.achieved["count"] == 3
    assert len(result.achieved["intervals_ms"]) == 2


def test_back_uses_cancel_button_before_escape(monkeypatch):
    import aegis.drivers.windows.input as module
    from aegis.drivers.windows.types import WindowInfo

    class TargetProc(Proc):
        def windows(self):
            return [WindowInfo(1, 11, "app.exe", "Form", "form", (0, 0, 100, 100))]

    monkeypatch.setattr(module.win32, "foreground_window", lambda: 1)
    monkeypatch.setattr(
        module.win32,
        "window_info",
        lambda hwnd: WindowInfo(hwnd, 11, "app.exe", "Form", "form", (0, 0, 100, 100)),
    )
    clicks = []
    monkeypatch.setattr(module.win32, "mouse_click", lambda *args: clicks.append(args))
    monkeypatch.setattr(
        module.win32, "send_key_events", lambda *args: (_ for _ in ()).throw(AssertionError())
    )
    original = screen()
    bounds = Bounds(x1=40, y1=50, x2=60, y2=70)
    locator = Locator(content_desc="İptal", class_name="Button", structural_path="1", bounds=bounds)
    cancel = UIElement(
        element_id="cancel",
        element_type=ElementType.BUTTON,
        content_desc="İptal",
        bounds=bounds,
        locator=locator,
    )
    current = original.model_copy(update={"elements": (*original.elements, cancel)})
    action = Action(action_id="back", type=ActionType.BACK, origin="explorer")
    result = WinInputPerformer(TargetProc(), Uia(), WindowsSection(), FakeClock()).perform(action, current)
    assert result.ok
    assert result.achieved["method"] == "cancel_button"
    assert clicks == [(50, 60)]


def test_grid_tap_outside_target_window_is_refused(monkeypatch):
    """(W9, ADR 0047 §3) Kör modda bile hedef pencerenin dışına tıklanmaz."""
    import aegis.drivers.windows.input as module
    from aegis.drivers.windows.types import WindowInfo

    target = WindowInfo(1, 11, "app.exe", "Form", "form", (100, 100, 500, 500))
    clicks: list[tuple[int, int]] = []
    monkeypatch.setattr(module.win32, "foreground_window", lambda: 1)
    monkeypatch.setattr(module.win32, "window_info", lambda hwnd: target)
    monkeypatch.setattr(module.win32, "mouse_click", lambda x, y, *rest: clicks.append((x, y)))
    performer = WinInputPerformer(Proc(), Uia(), WindowsSection(), FakeClock())
    blind = screen().model_copy(
        update={"elements": (), "tree_available": False, "viewport": Bounds(x1=100, y1=130, x2=500, y2=500)}
    )

    def grid_tap(x1: int, y1: int) -> Action:
        bounds = Bounds(x1=x1, y1=y1, x2=x1 + 40, y2=y1 + 40)
        locator = Locator(class_name="grid", structural_path="grid/0/0", bounds=bounds)
        return Action(action_id="", type=ActionType.TAP, target=locator, origin="explorer")

    inside = performer.perform(grid_tap(200, 200), blind)
    assert inside.ok, inside
    assert clicks == [(220, 220)]
    outside = performer.perform(grid_tap(600, 200), blind)
    assert outside.error_code == OUTSIDE_TARGET
    title_bar = performer.perform(grid_tap(200, 100), blind)  # istemci alanının üstü: başlık çubuğu
    assert title_bar.error_code == OUTSIDE_TARGET
    assert clicks == [(220, 220)]
