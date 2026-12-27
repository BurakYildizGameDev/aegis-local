"""WinInputPerformer birim testleri."""

from __future__ import annotations

from typing import Any, ClassVar

import pytest

from aegis.core.clock import FakeClock
from aegis.core.config import WindowsSection
from aegis.core.errors import DriverError
from aegis.core.models import (
    Action,
    ActionType,
    Bounds,
    ElementType,
    Locator,
    ResetLevel,
    ScreenState,
    UIElement,
)
from aegis.drivers.base import UNSUPPORTED
from aegis.drivers.windows import input as input_mod
from aegis.drivers.windows import keys
from aegis.drivers.windows.input import ELEMENT_NOT_FOUND, TARGET_NOT_FOREGROUND, WinInputPerformer
from aegis.drivers.windows.types import RawNode, WindowInfo
from aegis.drivers.windows.uia import UiaCallFailed


class FakeProc:
    def __init__(self, pids: set[int] | None = None, windows: list[WindowInfo] | None = None) -> None:
        self._pids = {11} if pids is None else pids
        default_win = [WindowInfo(1, 11, "app.exe", "Form", "form", (0, 0, 100, 200))]
        self._windows = default_win if windows is None else windows

    def pids(self) -> set[int]:
        return set(self._pids)

    def windows(self) -> list[WindowInfo]:
        return list(self._windows)


class FakeUia:
    def __init__(self, set_result: str | None = None, node_at: RawNode | None = None) -> None:
        self.set_result = set_result
        self.node_at = node_at
        self.set_calls: list[tuple[int, int, str, frozenset[int]]] = []

    def set_value(self, x: int, y: int, text: str, allowed_pids: frozenset[int]) -> str | None:
        self.set_calls.append((x, y, text, allowed_pids))
        return self.set_result

    def element_at(self, x: int, y: int) -> RawNode | None:
        del x, y
        return self.node_at


def _screen(elements: tuple[UIElement, ...] | None = None, *, is_target: bool = True) -> ScreenState:
    if elements is None:
        bounds = Bounds(x1=10, y1=20, x2=30, y2=40)
        locator = Locator(resource_id="edit", class_name="Edit", structural_path="0", bounds=bounds)
        elements = (
            UIElement(
                element_id="edit",
                element_type=ElementType.INPUT,
                bounds=bounds,
                locator=locator,
                editable=True,
            ),
        )
    return ScreenState(
        screen_hash="s:1",
        abstraction_level=1,
        foreground_app="app.exe",
        window_name="form",
        is_target_app=is_target,
        elements=elements,
        captured_at=0,
    )


def _act(
    kind: ActionType,
    *,
    action_id: str = "a1",
    target: Locator | None = None,
    payload: str | None = None,
    params: dict[str, Any] | None = None,
    origin: str = "explorer",
) -> Action:
    return Action(
        action_id=action_id,
        type=kind,
        target=target,
        payload=payload,
        params=params or {},
        origin=origin,
    )


def _patch_target_fg(monkeypatch: pytest.MonkeyPatch, hwnd: int = 1, pid: int = 11) -> WindowInfo:
    win = WindowInfo(hwnd, pid, "app.exe", "Form", "form", (0, 0, 100, 200))
    monkeypatch.setattr(input_mod.win32, "foreground_window", lambda: hwnd)
    monkeypatch.setattr(input_mod.win32, "window_info", lambda h: win if h == hwnd else None)
    return win


def test_wait_launch_and_reset_actions() -> None:
    clock = FakeClock(start=10.0)
    launched: list[str] = []
    resets: list[ResetLevel] = []

    no_hooks = WinInputPerformer(FakeProc(), FakeUia(), WindowsSection(), clock)
    assert no_hooks.perform(_act(ActionType.WAIT, params={"ms": 250}, origin="fuzzer"), _screen()).ok
    assert clock.now() == pytest.approx(10.25)

    assert no_hooks.perform(_act(ActionType.WAIT, params={"ms": -50}, origin="fuzzer"), _screen()).ok
    assert clock.now() == pytest.approx(10.25)

    assert no_hooks.perform(_act(ActionType.LAUNCH, origin="recovery"), _screen()).error_code == UNSUPPORTED
    assert no_hooks.perform(_act(ActionType.RESET, origin="recovery"), _screen()).error_code == UNSUPPORTED

    with_hooks = WinInputPerformer(
        FakeProc(),
        FakeUia(),
        WindowsSection(),
        clock,
        launch=lambda: launched.append("ok"),
        reset=resets.append,
    )
    assert with_hooks.perform(_act(ActionType.LAUNCH, origin="recovery"), _screen()).ok
    assert launched == ["ok"]
    res = with_hooks.perform(
        _act(ActionType.RESET, params={"level": "clear_data"}, origin="recovery"), _screen()
    )
    assert res.ok
    assert resets == [ResetLevel.CLEAR_DATA]


@pytest.mark.parametrize(
    "kind",
    [ActionType.ROTATE, ActionType.OPEN_DEEP_LINK, ActionType.START_COMPONENT, ActionType.SYSTEM],
)
def test_unsupported_actions_refused(kind: ActionType) -> None:
    performer = WinInputPerformer(FakeProc(), FakeUia(), WindowsSection(), FakeClock())
    result = performer.perform(_act(kind), _screen())
    assert not result.ok
    assert result.error_code == UNSUPPORTED


def test_unexpected_exception_returns_action_failed(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_target_fg(monkeypatch)

    def boom(*args: Any) -> None:
        raise RuntimeError("boom")

    monkeypatch.setattr(input_mod.win32, "mouse_click", boom)
    performer = WinInputPerformer(FakeProc(), FakeUia(), WindowsSection(), FakeClock())
    scr = _screen()
    result = performer.perform(_act(ActionType.TAP, target=scr.elements[0].locator), scr)
    assert not result.ok
    assert result.error_code == "ACTION_FAILED"
    assert result.error_detail == "RuntimeError: boom"


@pytest.mark.parametrize(
    "kind",
    [
        ActionType.TAP,
        ActionType.LONG_PRESS,
        ActionType.RAPID_TAP,
        ActionType.INPUT_TEXT,
        ActionType.CLEAR_TEXT,
        ActionType.KEY,
        ActionType.SCROLL,
        ActionType.SWIPE,
        ActionType.BACKGROUND,
        ActionType.FOREGROUND,
        ActionType.BACK,
    ],
)
def test_foreign_foreground_blocks_all_desktop_actions(
    monkeypatch: pytest.MonkeyPatch, kind: ActionType
) -> None:
    foreign = WindowInfo(2, 99, "other.exe", "Other", "other", (0, 0, 50, 50))
    monkeypatch.setattr(input_mod.win32, "foreground_window", lambda: 2)
    monkeypatch.setattr(input_mod.win32, "window_info", lambda hwnd: foreign if hwnd == 2 else None)

    def fail(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("yabancı ön planda girdi gönderilmemeli")

    for name in (
        "mouse_click",
        "mouse_drag",
        "mouse_wheel",
        "send_key_events",
        "post_close",
        "minimize",
        "restore",
    ):
        monkeypatch.setattr(input_mod.win32, name, fail)

    performer = WinInputPerformer(FakeProc(windows=[]), FakeUia(), WindowsSection(), FakeClock())
    scr = _screen()
    action = _act(
        kind,
        target=scr.elements[0].locator,
        payload="abc",
        params={"x1": 1, "y1": 1, "x2": 2, "y2": 2},
    )
    result = performer.perform(action, scr)
    assert not result.ok
    assert result.error_code == TARGET_NOT_FOREGROUND


def test_ensure_target_activates_backgrounded_window(monkeypatch: pytest.MonkeyPatch) -> None:
    target = WindowInfo(1, 11, "app.exe", "Form", "form", (0, 0, 100, 100))
    foreign = WindowInfo(2, 99, "other.exe", "Other", "other", (0, 0, 100, 100))
    state = {"fg": 2, "can_activate": True}
    clicks: list[tuple[Any, ...]] = []

    monkeypatch.setattr(input_mod.win32, "foreground_window", lambda: state["fg"])
    monkeypatch.setattr(input_mod.win32, "window_info", lambda h: target if h == 1 else foreign)
    monkeypatch.setattr(
        input_mod.win32,
        "activate",
        lambda h: state.update(fg=h if state["can_activate"] else 2) or state["can_activate"],
    )
    monkeypatch.setattr(input_mod.win32, "mouse_click", lambda *args: clicks.append(args))

    performer = WinInputPerformer(FakeProc(windows=[target]), FakeUia(), WindowsSection(), FakeClock())
    scr = _screen()
    ok_res = performer.perform(_act(ActionType.TAP, target=scr.elements[0].locator), scr)
    assert ok_res.ok
    assert clicks == [(20, 30)]

    state["fg"] = 2
    state["can_activate"] = False
    fail_res = performer.perform(_act(ActionType.TAP, target=scr.elements[0].locator), scr)
    assert not fail_res.ok
    assert fail_res.error_code == TARGET_NOT_FOREGROUND
    assert len(clicks) == 1


def test_tap_long_press_and_element_not_found(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_target_fg(monkeypatch)
    clicks: list[tuple[Any, ...]] = []
    monkeypatch.setattr(input_mod.win32, "mouse_click", lambda *args: clicks.append(args))

    performer = WinInputPerformer(FakeProc(), FakeUia(), WindowsSection(), FakeClock())
    scr = _screen()
    tap_res = performer.perform(_act(ActionType.TAP, target=scr.elements[0].locator), scr)
    long_res = performer.perform(_act(ActionType.LONG_PRESS, target=scr.elements[0].locator), scr)
    assert tap_res.ok
    assert tap_res.resolved_by == "resource_id"
    assert long_res.ok
    assert clicks == [(20, 30), (20, 30, "right")]

    assert performer.perform(_act(ActionType.TAP), scr).error_code == ELEMENT_NOT_FOUND
    missing = Locator(
        resource_id="yok", class_name="Button", structural_path="9/9", bounds=Bounds(x1=0, y1=0, x2=0, y2=0)
    )
    assert performer.perform(_act(ActionType.TAP, target=missing), scr).error_code == ELEMENT_NOT_FOUND


def test_rapid_tap_timing_and_midway_interruption(monkeypatch: pytest.MonkeyPatch) -> None:
    target = _patch_target_fg(monkeypatch)
    foreign = WindowInfo(2, 99, "other.exe", "Other", "other", (0, 0, 100, 100))
    clicks: list[tuple[Any, ...]] = []
    sleeps: list[float] = []
    now = {"t": 100.0}

    def fake_perf() -> float:
        now["t"] += 0.005
        return now["t"]

    def fake_sleep(dt: float) -> None:
        sleeps.append(dt)
        now["t"] += dt

    monkeypatch.setattr(input_mod.time, "perf_counter", fake_perf)
    monkeypatch.setattr(input_mod.time, "sleep", fake_sleep)
    monkeypatch.setattr(input_mod.win32, "window_info", lambda h: target if h == 1 else foreign)
    monkeypatch.setattr(input_mod.win32, "mouse_click", lambda *args: clicks.append(args))

    performer = WinInputPerformer(FakeProc(windows=[target]), FakeUia(), WindowsSection(), FakeClock())
    scr = _screen()
    res = performer.perform(
        _act(
            ActionType.RAPID_TAP,
            target=scr.elements[0].locator,
            params={"count": 3, "interval_ms": 20},
            origin="stress",
        ),
        scr,
    )
    assert res.ok
    assert res.achieved["count"] == 3
    assert res.achieved["target_interval_ms"] == 20
    assert len(res.achieved["intervals_ms"]) == 2
    assert res.achieved["mean_interval_ms"] is not None
    assert len(sleeps) == 3

    # İkinci tıklamada ön plan kaybedilirse yarıda kesilir.
    checks = iter([1, 1, 2, 2])
    monkeypatch.setattr(input_mod.win32, "foreground_window", lambda: next(checks, 2))
    monkeypatch.setattr(input_mod.win32, "activate", lambda hwnd: False)
    clicks.clear()
    interrupted = performer.perform(
        _act(
            ActionType.RAPID_TAP,
            target=scr.elements[0].locator,
            params={"count": 5, "interval_ms": 0},
            origin="stress",
        ),
        scr,
    )
    assert interrupted.ok
    assert interrupted.achieved["count"] == 1
    assert interrupted.achieved["intervals_ms"] == []
    assert interrupted.achieved["mean_interval_ms"] is None
    assert len(clicks) == 1


def test_input_text_value_forced_keys_and_clear_text(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_target_fg(monkeypatch)
    monkeypatch.setattr(input_mod.win32, "mouse_click", lambda *args: None)
    sent_keys: list[keys.KeyEvent] = []
    monkeypatch.setattr(input_mod.win32, "send_key_events", lambda evs: sent_keys.extend(evs))

    node = RawNode(control_type=50004, value="x" * 5000)
    uia_value = FakeUia(set_result="merhaba", node_at=node)
    performer = WinInputPerformer(FakeProc(), uia_value, WindowsSection(), FakeClock())
    scr = _screen()
    target = scr.elements[0].locator

    res_val = performer.perform(
        _act(ActionType.INPUT_TEXT, target=target, payload="merhaba", origin="fuzzer"), scr
    )
    assert res_val.ok
    assert res_val.achieved == {"method": "value", "length": 7}
    assert res_val.text_after is not None
    assert len(res_val.text_after) == 4096
    assert sent_keys == []

    # input_method: keys ValuePattern yolunu atlar.
    res_forced = performer.perform(
        _act(
            ActionType.INPUT_TEXT,
            target=target,
            payload="ab",
            params={"input_method": "keys"},
            origin="fuzzer",
        ),
        scr,
    )
    assert res_forced.ok
    assert res_forced.achieved == {"method": "keys", "length": 2}
    assert len(uia_value.set_calls) == 1
    assert sent_keys == keys.combo_events("ctrl+a") + keys.text_events("ab")

    # CLEAR_TEXT ValuePattern yolu.
    res_clear_val = performer.perform(_act(ActionType.CLEAR_TEXT, target=target, origin="fuzzer"), scr)
    assert res_clear_val.ok
    assert res_clear_val.achieved == {"method": "value", "length": 0}
    assert uia_value.set_calls[-1][:3] == (20, 30, "")

    # CLEAR_TEXT ValuePattern yoksa delete tuşu yoluna düşer.
    sent_keys.clear()
    uia_none = FakeUia(set_result=None, node_at=None)
    perf_none = WinInputPerformer(FakeProc(), uia_none, WindowsSection(), FakeClock())
    res_input_fallback = perf_none.perform(
        _act(ActionType.INPUT_TEXT, target=target, payload="selam", origin="fuzzer"), scr
    )
    assert res_input_fallback.ok
    assert res_input_fallback.achieved == {"method": "keys", "length": 5}
    assert res_input_fallback.text_after is None
    assert sent_keys == keys.combo_events("ctrl+a") + keys.text_events("selam")

    sent_keys.clear()
    res_clear_keys = perf_none.perform(_act(ActionType.CLEAR_TEXT, target=target, origin="fuzzer"), scr)
    assert res_clear_keys.ok
    assert res_clear_keys.achieved == {"method": "keys", "length": 0}
    assert res_clear_keys.text_after is None
    assert sent_keys == keys.combo_events("ctrl+a") + keys.combo_events("delete")


def test_text_is_typed_when_the_provider_rejects_the_value(monkeypatch: pytest.MonkeyPatch) -> None:
    """AppFlowy (Flutter): `SetValue` her seferinde E_FAIL veriyordu, hiçbir alana yazılamadı."""

    class Rejecting(FakeUia):
        def set_value(self, x: int, y: int, text: str, allowed_pids: frozenset[int]) -> str | None:
            raise UiaCallFailed("UIA hatası: E_FAIL")

        def element_at(self, x: int, y: int) -> RawNode | None:
            raise UiaCallFailed("UIA hatası: E_FAIL")

    class Foreign(FakeUia):
        def set_value(self, x: int, y: int, text: str, allowed_pids: frozenset[int]) -> str | None:
            raise DriverError("UIA öğesi hedef sürece ait değil")

    _patch_target_fg(monkeypatch)
    monkeypatch.setattr(input_mod.win32, "mouse_click", lambda *args: None)
    sent: list[keys.KeyEvent] = []
    monkeypatch.setattr(input_mod.win32, "send_key_events", lambda evs: sent.extend(evs))
    scr = _screen()
    act = _act(ActionType.INPUT_TEXT, target=scr.elements[0].locator, payload="selam", origin="fuzzer")

    clock = FakeClock(start=5.0)
    typed = WinInputPerformer(FakeProc(), Rejecting(), WindowsSection(), clock).perform(act, scr)
    assert typed.ok
    assert clock.now() == pytest.approx(5.0 + input_mod.SELECT_SETTLE_S)  # seçim uygulanmadan yazılmaz
    assert typed.achieved == {"method": "keys", "length": 5}
    assert sent == keys.combo_events("ctrl+a") + keys.text_events("selam")

    sent.clear()  # başka uygulamanın öğesine klavyeyle de yazılmaz
    assert not WinInputPerformer(FakeProc(), Foreign(), WindowsSection(), FakeClock()).perform(act, scr).ok
    assert sent == []


def test_rejected_value_is_read_back_after_typing_ends(monkeypatch: pytest.MonkeyPatch) -> None:
    """AppFlowy: hemen okunan "sel" kısalmış metin sanılıyordu; boş metin de alanı temizlemiyordu."""

    class Slow(FakeUia):
        values: ClassVar[list[str]] = []

        def set_value(self, x: int, y: int, text: str, allowed_pids: frozenset[int]) -> str | None:
            raise UiaCallFailed("UIA hatası: E_FAIL")

        def element_at(self, x: int, y: int) -> RawNode | None:
            value = self.values.pop(0) if len(self.values) > 1 else self.values[0]
            return RawNode(control_type=50004, value=value, rect=(10, 20, 30, 40))

    _patch_target_fg(monkeypatch)
    monkeypatch.setattr(input_mod.win32, "mouse_click", lambda *args: None)
    monkeypatch.setattr(input_mod.win32, "edit_text_limit", lambda *args: None)
    sent: list[keys.KeyEvent] = []
    monkeypatch.setattr(input_mod.win32, "send_key_events", lambda evs: sent.extend(evs))
    scr = _screen()

    def typed(payload: str, values: list[str]) -> tuple[str | None, float]:
        Slow.values, clock = values, FakeClock()
        act = _act(ActionType.INPUT_TEXT, target=scr.elements[0].locator, payload=payload, origin="fuzzer")
        start = clock.now()
        result = WinInputPerformer(FakeProc(), Slow(), WindowsSection(), clock).perform(act, scr)
        return result.text_after, clock.now() - start

    assert typed("selam", ["", "eski", "sel", "sela", "selam"])[0] == "selam"
    value, waited = typed("selam", ["", "sel"])  # alan gerçekten kısaltıyorsa sonsuza kadar beklenmez
    assert value == "sel"
    assert waited < 1.5
    sent.clear()
    assert typed("", ["eski", "eski", ""])[0] == ""
    assert sent == keys.combo_events("ctrl+a") + keys.combo_events("delete")


def test_input_text_stops_between_chunks_on_foreign_foreground(monkeypatch: pytest.MonkeyPatch) -> None:
    target_win = WindowInfo(1, 11, "app.exe", "Form", "form", (0, 0, 100, 100))
    foreign_win = WindowInfo(2, 99, "other.exe", "Other", "other", (0, 0, 100, 100))
    # 1) dış _ensure_target -> 1, 2) ilk parça -> 1, 3) ikinci parça -> 2 (activate başarısız)
    fg_seq = iter([1, 1, 2, 2])
    monkeypatch.setattr(input_mod.win32, "foreground_window", lambda: next(fg_seq, 2))
    monkeypatch.setattr(input_mod.win32, "window_info", lambda h: target_win if h == 1 else foreign_win)
    monkeypatch.setattr(input_mod.win32, "activate", lambda hwnd: False)
    monkeypatch.setattr(input_mod.win32, "mouse_click", lambda *args: None)

    sent_batches: list[list[keys.KeyEvent]] = []
    monkeypatch.setattr(input_mod.win32, "send_key_events", lambda evs: sent_batches.append(list(evs)))

    performer = WinInputPerformer(FakeProc(windows=[target_win]), FakeUia(), WindowsSection(), FakeClock())
    scr = _screen()
    res = performer.perform(
        _act(ActionType.INPUT_TEXT, target=scr.elements[0].locator, payload="a" * 200, origin="fuzzer"),
        scr,
    )
    assert not res.ok
    assert res.error_code == TARGET_NOT_FOREGROUND
    assert res.error_detail is not None
    assert "256" in res.error_detail
    # ctrl+a + yalnızca ilk 256 olaylık parça gönderilmiş olmalı.
    assert [len(b) for b in sent_batches] == [len(keys.combo_events("ctrl+a")), 256]


def test_key_action_valid_and_unknown(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_target_fg(monkeypatch)
    sent: list[keys.KeyEvent] = []
    monkeypatch.setattr(input_mod.win32, "send_key_events", lambda evs: sent.extend(evs))

    performer = WinInputPerformer(FakeProc(), FakeUia(), WindowsSection(), FakeClock())
    scr = _screen()
    res_ok = performer.perform(_act(ActionType.KEY, params={"key": "ctrl+a"}), scr)
    assert res_ok.ok
    assert res_ok.achieved == {"key": "ctrl+a"}
    assert sent == keys.combo_events("ctrl+a")

    sent.clear()
    assert performer.perform(_act(ActionType.KEY, payload="enter"), scr).ok
    assert sent == keys.combo_events("enter")

    sent.clear()
    res_bad = performer.perform(_act(ActionType.KEY, params={"key": "bilinmeyen_tus"}), scr)
    assert not res_bad.ok
    assert res_bad.error_code == UNSUPPORTED
    assert sent == []


@pytest.mark.parametrize(
    ("direction", "expected_clicks", "expected_horizontal"),
    [
        ("down", -5, False),
        ("forward", -5, False),
        ("up", 5, False),
        ("backward", 5, False),
        ("left", -5, True),
        ("right", 5, True),
    ],
)
def test_scroll_directions(
    monkeypatch: pytest.MonkeyPatch, direction: str, expected_clicks: int, expected_horizontal: bool
) -> None:
    _patch_target_fg(monkeypatch)
    wheels: list[tuple[int, int, int, bool]] = []
    monkeypatch.setattr(input_mod.win32, "mouse_wheel", lambda *args: wheels.append(args))

    performer = WinInputPerformer(FakeProc(), FakeUia(), WindowsSection(), FakeClock())
    scr = _screen()
    res = performer.perform(
        _act(
            ActionType.SCROLL,
            target=scr.elements[0].locator,
            params={"direction": direction, "clicks": 5},
        ),
        scr,
    )
    assert res.ok
    assert wheels == [(20, 30, expected_clicks, expected_horizontal)]


def test_scroll_window_center_and_unknown_direction(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_target_fg(monkeypatch)
    wheels: list[tuple[int, int, int, bool]] = []
    monkeypatch.setattr(input_mod.win32, "mouse_wheel", lambda *args: wheels.append(args))

    performer = WinInputPerformer(FakeProc(), FakeUia(), WindowsSection(), FakeClock())
    scr = _screen()
    assert performer.perform(_act(ActionType.SCROLL), scr).ok
    assert wheels == [(50, 100, -3, False)]

    bad = performer.perform(_act(ActionType.SCROLL, params={"direction": "capraz"}), scr)
    assert bad.error_code == UNSUPPORTED
    assert len(wheels) == 1

    performer_no_win = WinInputPerformer(FakeProc(windows=[]), FakeUia(), WindowsSection(), FakeClock())
    assert performer_no_win.perform(_act(ActionType.SCROLL), scr).ok
    assert wheels[-1] == (0, 0, -3, False)


def test_swipe_points_directions_and_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_target_fg(monkeypatch)
    drags: list[tuple[int, int, int, int, float]] = []
    monkeypatch.setattr(input_mod.win32, "mouse_drag", lambda *args: drags.append(args))

    performer = WinInputPerformer(FakeProc(), FakeUia(), WindowsSection(), FakeClock())
    scr = _screen()
    pts_res = performer.perform(
        _act(ActionType.SWIPE, params={"x1": 10, "y1": 20, "x2": 80, "y2": 90, "duration_s": 0.5}),
        scr,
    )
    assert pts_res.ok
    assert pts_res.achieved == {"from": [10, 20], "to": [80, 90]}
    assert drags[-1] == (10, 20, 80, 90, 0.5)

    for direction, expected in (
        ("up", (50, 160, 50, 40)),
        ("down", (50, 40, 50, 160)),
        ("left", (80, 100, 20, 100)),
        ("right", (20, 100, 80, 100)),
    ):
        dir_res = performer.perform(_act(ActionType.SWIPE, params={"direction": direction}), scr)
        assert dir_res.ok
        assert drags[-1][:4] == expected

    bad_dir = performer.perform(_act(ActionType.SWIPE, params={"direction": "diag"}), scr)
    assert bad_dir.error_code == UNSUPPORTED
    no_win = WinInputPerformer(FakeProc(windows=[]), FakeUia(), WindowsSection(), FakeClock()).perform(
        _act(ActionType.SWIPE, params={"direction": "up"}), scr
    )
    assert no_win.error_code == ELEMENT_NOT_FOUND


def test_back_strategies_escape_close_and_count(monkeypatch: pytest.MonkeyPatch) -> None:
    target1 = WindowInfo(1, 11, "app.exe", "Form", "form", (0, 0, 100, 100))
    target2 = WindowInfo(2, 11, "app.exe", "Form2", "form2", (0, 0, 100, 100))
    fg = {"hwnd": 1}
    monkeypatch.setattr(input_mod.win32, "foreground_window", lambda: fg["hwnd"])
    monkeypatch.setattr(input_mod.win32, "window_info", lambda h: target1 if h == 1 else target2)

    sent_keys: list[keys.KeyEvent] = []
    closed_hwnds: list[int] = []
    back_notes: list[str] = []
    monkeypatch.setattr(input_mod.win32, "send_key_events", lambda evs: sent_keys.extend(evs))
    monkeypatch.setattr(input_mod.win32, "post_close", lambda h: closed_hwnds.append(h))

    clock = FakeClock()
    scr = _screen()
    act = _act(ActionType.BACK)

    # 1) back_strategy="escape": hwnd değişmese bile post_close çağrılmaz.
    p_esc = WinInputPerformer(
        FakeProc(),
        FakeUia(),
        WindowsSection(back_strategy="escape"),
        clock,
        on_back_close=lambda: back_notes.append("c"),
    )
    r_esc = p_esc.perform(act, scr)
    assert r_esc.ok
    assert r_esc.achieved == {"method": "escape"}
    assert sent_keys == keys.combo_events("escape")
    assert closed_hwnds == []
    assert clock.now() == pytest.approx(0.4)

    # 2) escape_then_close: Esc sonrası ön plan değişirse post_close çağrılmaz.
    sent_keys.clear()
    monkeypatch.setattr(
        input_mod.win32, "send_key_events", lambda evs: (sent_keys.extend(evs), fg.update(hwnd=2))
    )
    p_etc = WinInputPerformer(
        FakeProc(),
        FakeUia(),
        WindowsSection(back_strategy="escape_then_close"),
        clock,
        on_back_close=lambda: back_notes.append("c"),
    )
    r_changed = p_etc.perform(act, scr)
    assert r_changed.ok
    assert r_changed.achieved == {"method": "escape"}
    assert closed_hwnds == []

    # 3) escape_then_close: Esc sonrası ön plan değişmezse post_close ve on_back_close çağrılır.
    fg["hwnd"] = 1
    sent_keys.clear()
    monkeypatch.setattr(input_mod.win32, "send_key_events", lambda evs: sent_keys.extend(evs))
    r_closed = p_etc.perform(act, scr)
    assert r_closed.ok
    assert r_closed.achieved == {"method": "close"}
    assert closed_hwnds == [1]
    assert back_notes == ["c"]

    # 4) back_strategy="close" ve count=2: Esc göndermeden iki kez post_close.
    sent_keys.clear()
    closed_hwnds.clear()
    back_notes.clear()
    p_close = WinInputPerformer(
        FakeProc(),
        FakeUia(),
        WindowsSection(back_strategy="close"),
        clock,
        on_back_close=lambda: back_notes.append("c"),
    )
    r_count = p_close.perform(_act(ActionType.BACK, params={"count": 2}, origin="stress"), scr)
    assert r_count.ok
    assert r_count.achieved == {"method": "close"}
    assert sent_keys == []
    assert closed_hwnds == [1, 1]
    assert back_notes == ["c", "c"]


def test_back_foreign_screen_activates_only_and_cancel_button(monkeypatch: pytest.MonkeyPatch) -> None:
    target = WindowInfo(1, 11, "app.exe", "Form", "form", (0, 0, 100, 100))
    foreign = WindowInfo(2, 99, "other.exe", "Other", "other", (0, 0, 100, 100))
    fg = {"hwnd": 2}
    clicks: list[tuple[Any, ...]] = []
    sent_keys: list[keys.KeyEvent] = []
    closed: list[int] = []

    monkeypatch.setattr(input_mod.win32, "foreground_window", lambda: fg["hwnd"])
    monkeypatch.setattr(input_mod.win32, "window_info", lambda h: target if h == 1 else foreign)
    monkeypatch.setattr(input_mod.win32, "activate", lambda h: fg.update(hwnd=h) or True)
    monkeypatch.setattr(input_mod.win32, "mouse_click", lambda *args: clicks.append(args))
    monkeypatch.setattr(input_mod.win32, "send_key_events", lambda evs: sent_keys.extend(evs))
    monkeypatch.setattr(input_mod.win32, "post_close", lambda h: closed.append(h))

    performer = WinInputPerformer(FakeProc(windows=[target]), FakeUia(), WindowsSection(), FakeClock())
    foreign_scr = _screen(elements=(), is_target=False)
    r_foreign = performer.perform(_act(ActionType.BACK), foreign_scr)
    assert r_foreign.ok
    assert r_foreign.achieved == {"method": "activate"}
    assert fg["hwnd"] == 1
    assert clicks == []
    assert sent_keys == []
    assert closed == []

    cancel_bounds = Bounds(x1=40, y1=60, x2=80, y2=90)
    cancel_btn = UIElement(
        element_id="cancel",
        element_type=ElementType.BUTTON,
        content_desc="&İptal",
        bounds=cancel_bounds,
        locator=Locator(
            resource_id="btnCancel", class_name="Button", structural_path="0/1", bounds=cancel_bounds
        ),
        clickable=True,
    )
    r_cancel = performer.perform(_act(ActionType.BACK), _screen(elements=(cancel_btn,), is_target=True))
    assert r_cancel.ok
    assert r_cancel.achieved == {"method": "cancel_button"}
    assert clicks == [(60, 75)]
    assert sent_keys == []
    assert closed == []


def test_background_and_foreground_actions(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_target_fg(monkeypatch)
    w1 = WindowInfo(1, 11, "app.exe", "Form", "form", (0, 0, 100, 100))
    w2 = WindowInfo(3, 11, "app.exe", "Tool", "tool", (0, 0, 50, 50))
    minimized: list[int] = []
    restored: list[int] = []
    activated: list[int] = []
    monkeypatch.setattr(input_mod.win32, "minimize", minimized.append)
    monkeypatch.setattr(input_mod.win32, "restore", restored.append)
    monkeypatch.setattr(input_mod.win32, "activate", lambda h: activated.append(h) or True)

    performer = WinInputPerformer(FakeProc(windows=[w1, w2]), FakeUia(), WindowsSection(), FakeClock())
    scr = _screen()
    bg_res = performer.perform(_act(ActionType.BACKGROUND, origin="stress"), scr)
    fg_res = performer.perform(_act(ActionType.FOREGROUND, origin="stress"), scr)
    assert bg_res.ok
    assert bg_res.achieved == {"method": "background"}
    assert fg_res.ok
    assert fg_res.achieved == {"method": "foreground"}
    assert minimized == [1, 3]
    assert restored == [1, 3]
    assert activated == [1, 3]


def test_value_path_respects_edit_text_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    """(W9) ValuePattern (WM_SETTEXT) Edit'in EM_LIMITTEXT sınırını aşar; değer yolu metni sınıra kırpar."""
    _patch_target_fg(monkeypatch)
    monkeypatch.setattr(input_mod.win32, "mouse_click", lambda *args: None)
    sorulan: list[int] = []
    monkeypatch.setattr(input_mod.win32, "edit_text_limit", lambda x, y, hwnd=0: sorulan.append(hwnd) or 3)
    uia = FakeUia(set_result="abc", node_at=RawNode(control_type=50004, hwnd=77))
    performer = WinInputPerformer(FakeProc(), uia, WindowsSection(), FakeClock())
    scr = _screen()
    res = performer.perform(
        _act(ActionType.INPUT_TEXT, target=scr.elements[0].locator, payload="abcdef", origin="fuzzer"), scr
    )
    assert res.ok
    assert uia.set_calls[0][2] == "abc"
    assert sorulan[0] == 77  # sınır, değerin yazılacağı UIA öğesinin penceresinden okunur
    assert res.achieved == {"method": "value", "length": 3, "truncated_to_limit": 3}
    # Sınırdan kısa metin olduğu gibi gider, not düşülmez.
    res2 = performer.perform(
        _act(ActionType.INPUT_TEXT, target=scr.elements[0].locator, payload="ab", origin="fuzzer"), scr
    )
    assert uia.set_calls[1][2] == "ab"
    assert res2.achieved == {"method": "value", "length": 2}
