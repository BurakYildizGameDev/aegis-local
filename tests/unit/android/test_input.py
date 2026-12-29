from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from aegis.core.clock import FakeClock
from aegis.core.config import AndroidInputConfig
from aegis.core.errors import DriverError, NotLaunchable
from aegis.core.models import Action, ActionResult, ActionType, Bounds, Locator, ScreenState
from aegis.drivers.android.adb import CompletedCommand
from aegis.drivers.android.device_state import DeviceStateGuard
from aegis.drivers.android.input import (
    AppTarget,
    InputPerformer,
    LocatorResolver,
    keyboard_shown,
    parse_total_time,
    summarize_text,
)
from aegis.drivers.android.ui import parse_hierarchy

from .fakes import FakeAdb, FakeU2, done, fixture

PKG = "com.aegis.target"


def screen(name: str = "ui_view_login.xml") -> ScreenState:
    elements = tuple(parse_hierarchy(fixture(name), PKG, (), (1080, 2400)))
    return ScreenState(
        screen_hash="s:x",
        abstraction_level=1,
        foreground_app=PKG,
        window_name=".X",
        is_target_app=True,
        elements=elements,
        captured_at=0.0,
    )


def element(state: ScreenState, rid: str) -> Any:
    return next(e for e in state.elements if e.locator.resource_id == rid)


def action(
    type_: ActionType, target: Locator | None = None, payload: str | None = None, **params: Any
) -> Action:
    return Action(
        action_id="A000001", type=type_, target=target, payload=payload, params=params, origin="explorer"
    )


def make(tmp_path: Path | None = None, **kwargs: Any) -> tuple[InputPerformer, FakeU2, FakeAdb]:
    device, adb = FakeU2(), FakeAdb()
    guard = None
    if tmp_path is not None:
        guard = DeviceStateGuard.create(adb, tmp_path / "g.json", "r", "emulator-5554", "t")
    performer = InputPerformer(
        device,
        adb,
        FakeClock(),
        AndroidInputConfig(**kwargs),
        AppTarget(PKG, ".LoginActivity"),
        (1080, 2400),
        guard=guard,
    )
    return performer, device, adb


# ---------------------------------------------------------------- LocatorResolver
def test_resolver_priority() -> None:
    state = screen()
    button = element(state, "com.aegis.target:id/login_button")
    resolved = LocatorResolver.resolve(button.locator, state)
    assert resolved is not None
    assert (resolved.resolved_by, resolved.bounds) == ("resource_id", button.bounds)
    moved = button.locator.model_copy(update={"resource_id": None, "content_desc": None})
    by_text = LocatorResolver.resolve(moved, state)
    assert by_text is not None
    assert by_text.resolved_by == "text"
    by_path = LocatorResolver.resolve(moved.model_copy(update={"text": None}), state)
    assert by_path is not None
    assert by_path.resolved_by == "structural_path"
    ghost = Locator(class_name="X", structural_path="9/9", bounds=Bounds(x1=1, y1=2, x2=3, y2=4))
    fallback = LocatorResolver.resolve(ghost, state)
    assert fallback is not None
    assert fallback.resolved_by == "bounds"
    assert (
        LocatorResolver.resolve(ghost.model_copy(update={"bounds": Bounds(x1=0, y1=0, x2=0, y2=0)}), state)
        is None
    )
    desc = Locator(
        content_desc="d", class_name="X", structural_path="9", bounds=Bounds(x1=0, y1=0, x2=0, y2=0)
    )
    assert LocatorResolver.resolve(desc, state) is None


def test_resolver_disambiguates_duplicates() -> None:
    state = screen("ui_compose_main.xml")
    items = [e for e in state.elements if e.locator.resource_id == "note_item"]
    second = LocatorResolver.resolve(items[1].locator, state)
    assert second is not None
    assert second.element == items[1]
    nearest = items[1].locator.model_copy(update={"structural_path": "x"})
    resolved = LocatorResolver.resolve(nearest, state)
    assert resolved is not None
    assert resolved.element == items[1]  # en yakın sınır


# ---------------------------------------------------------------- performer
def test_tap_long_press_and_fallbacks() -> None:
    performer, device, adb = make()
    state = screen()
    target = element(state, "com.aegis.target:id/login_button").locator
    result = performer.perform(action(ActionType.TAP, target), state)
    assert result.ok
    assert result.resolved_by == "resource_id"
    assert device.log[-1][0] == "click"
    device.fail.update({"click", "long_click"})
    assert performer.perform(action(ActionType.TAP, target), state).ok
    assert adb.calls[-1][1].startswith("input tap")
    assert performer.perform(action(ActionType.LONG_PRESS, target), state).ok
    assert adb.calls[-1][1].startswith("input swipe")
    missing = performer.perform(action(ActionType.TAP, None), state)
    assert (missing.ok, missing.error_code) == (False, "ELEMENT_NOT_FOUND")


def test_input_text_direct_selector_unicode_and_long() -> None:
    performer, device, _adb = make()
    state = screen()
    email = element(state, "com.aegis.target:id/email").locator
    text = "Ünïcödé 🙂👍🏽 " + "x" * 9990
    result = performer.perform(action(ActionType.INPUT_TEXT, email, text), state)
    assert result.ok, result.error_detail
    assert device.selectors[0] == {
        "resourceId": "com.aegis.target:id/email",
        "packageName": PKG,
        "instance": 0,
    }
    assert not any(entry[0] == "click" for entry in device.log)  # dokunmadan, klavyesiz
    assert result.achieved["method"] == "set_text"
    assert result.achieved["text_after_length"] == len(text)
    assert result.text_after is not None
    assert result.text_after.startswith("len=")  # uzun metin: uzunluk + hash
    device.max_len = 5000
    truncated = performer.perform(action(ActionType.INPUT_TEXT, email, "y" * 6000), state)
    assert truncated.achieved["text_after_length"] == 5000  # alanın kestiği görünür


def test_input_text_without_id_and_send_keys_fallback() -> None:
    called: list[bool] = []
    performer, device, _adb = make(long_text_chunk=4)
    performer.on_ime_needed = lambda: called.append(True)
    state = screen("ui_webview.xml".replace("x", "x"))
    state = ScreenState(
        **{
            **state.model_dump(),
            "elements": tuple(
                parse_hierarchy(fixture("ui_webview.xml"), "com.example.web", (), (1080, 2400))
            ),
        }
    )
    field = next(e for e in state.elements if e.editable)
    device.missing_ids.add("username")  # id var ama seçiciyle bulunamıyor → dokun + odaklı
    device.screens = [fixture("ui_webview.xml")]  # alan hâlâ ekranda
    device.set_text_error = RuntimeError("ACTION_SET_TEXT başarısız")
    result = performer.perform(action(ActionType.INPUT_TEXT, field.locator, "abcdefghij"), state)
    assert result.ok
    assert result.achieved["method"] == "send_keys"
    assert called == [True]
    assert [e for e in device.log if e[0] == "send_keys"] == [
        ("send_keys", 4),
        ("send_keys", 4),
        ("send_keys", 2),
    ]
    assert device.selectors[-1] == {"focused": True, "packageName": PKG}
    device.get_text_error = RuntimeError("okunamadı")
    unread = performer.perform(action(ActionType.INPUT_TEXT, field.locator, "z"), state)
    assert unread.text_after is None


@pytest.mark.parametrize("kind", [ActionType.INPUT_TEXT, ActionType.CLEAR_TEXT])
@pytest.mark.parametrize("vanishes", ["before", "while"])
def test_field_that_left_the_screen_is_not_typed_elsewhere(kind: ActionType, vanishes: str) -> None:
    """Düzenleyici "Kaydet"ten 1,5 sn sonra kapanır; yedek yol yeni ekranda başka yere dokunup yazıyordu."""
    performer, device, adb = make()
    called: list[bool] = []
    performer.on_ime_needed = lambda: called.append(True)
    state = screen()
    email = "com.aegis.target:id/email"
    device.screens = [fixture("ui_compose_main.xml")]  # giriş ekranının yerine ana ekran geldi
    if vanishes == "before":
        device.missing_ids.add(email)
    else:
        device.set_text_error = device.clear_error = RuntimeError("UiObjectNotFoundError")
    result = performer.perform(action(kind, element(state, email).locator, "abc"), state)
    assert (result.ok, result.error_code) == (False, "ELEMENT_NOT_FOUND")
    assert not [e for e in device.log if e[0] in {"click", "send_keys", "clear_text"}]
    assert not any("KEYCODE_DEL" in c[-1] for c in adb.calls)
    assert called == []  # cihazın klavyesi boşuna değiştirilmez


def test_keyboard_hidden_after_input() -> None:
    performer, device, adb = make()
    adb.shell_handler = lambda argv: (
        done("mInputShown=true\n") if argv[:2] == ["dumpsys", "input_method"] else None
    )
    state = screen()
    performer.perform(
        action(ActionType.INPUT_TEXT, element(state, "com.aegis.target:id/email").locator, "a"), state
    )
    assert ("press", "back") in device.log
    quiet, device2, _ = make(hide_keyboard_after_input=False)
    quiet.perform(
        action(ActionType.INPUT_TEXT, element(state, "com.aegis.target:id/email").locator, "a"), state
    )
    assert ("press", "back") not in device2.log


def test_clear_text_and_fallback() -> None:
    performer, device, adb = make()
    state = screen()
    email = element(state, "com.aegis.target:id/email").locator
    device.text = "dolu"
    assert performer.perform(action(ActionType.CLEAR_TEXT, email), state).ok
    assert device.text == ""
    device.clear_error = RuntimeError("yok")
    assert performer.perform(action(ActionType.CLEAR_TEXT, email), state).ok
    assert any("KEYCODE_DEL" in c[-1] for c in adb.calls)


def test_scroll_steps_follow_the_measured_device_speed() -> None:
    performer, device, _ = make()
    clock = performer.clock
    step_s = 0.035
    device.on_swipe = lambda steps: clock.sleep(steps * step_s)
    state = screen()
    for _ in range(3):
        assert performer.perform(action(ActionType.SCROLL), state).ok
    assert device.swipe_steps == [60, 10, 10]  # yavaş emülatörde 2,1 sn yerine 0,35 sn
    step_s = 0.012
    for _ in range(2):
        assert performer.perform(action(ActionType.SCROLL), state).ok
    assert device.swipe_steps[-1] == 25  # hızlanınca adım artar, süre yine 0,3 sn
    step_s = 0.001
    for _ in range(3):
        assert performer.perform(action(ActionType.SCROLL), state).ok
    assert device.swipe_steps[-1] == 60


def test_swipe_takes_the_requested_time_on_a_slow_device() -> None:
    """Oyunda ölçüldü (51649635670): 0,3 sn'lik sürükleme 1,5-1,9 sn sürüyordu."""
    performer, device, _ = make()
    clock = performer.clock
    device.on_swipe = lambda steps: clock.sleep(steps * 0.03)
    state = screen("ui_compose_main.xml")
    for way in ("left", "up"):
        assert performer.perform(action(ActionType.SWIPE, direction=way), state).ok
    assert performer.perform(action(ActionType.SWIPE, direction="up", duration_s=1.5), state).ok
    assert device.swipe_steps == [60, 10, 50]


@pytest.mark.parametrize(
    ("size", "bounds", "start", "end"),
    [
        ((2400, 1080), Bounds(x1=128, y1=479, x2=2400, y2=1080), 972, 539),  # deskclock, 52392328143
        ((1080, 2400), Bounds(x1=0, y1=2211, x2=1080, y2=2337), 2292, 2224),
        ((1080, 2400), Bounds(x1=0, y1=544, x2=1080, y2=2400), 2214, 730),  # alana değmiyor
        ((1080, 2400), Bounds(x1=0, y1=2300, x2=1080, y2=2400), 2390, 2310),  # bütünüyle alanda
    ],
)
def test_scroll_does_not_start_in_the_home_gesture_area(
    size: tuple[int, int], bounds: Bounds, start: int, end: int
) -> None:
    performer, _, _ = make()
    performer.screen_size = size
    state = screen("ui_compose_main.xml")
    lst = element(state, "notes_list")
    state = state.model_copy(
        update={
            "elements": tuple(
                e.model_copy(update={"bounds": bounds}) if e.locator == lst.locator else e
                for e in state.elements
            )
        }
    )
    result = performer.perform(action(ActionType.SCROLL, lst.locator, direction="down"), state)
    assert result.achieved["points"][1::2] == [start, end]


def test_swipe_scroll_keys() -> None:
    performer, device, adb = make()
    state = screen("ui_compose_main.xml")
    swiped = performer.perform(action(ActionType.SWIPE, direction="left"), state)
    assert swiped.achieved["points"] == [972, 1200, 108, 1200]
    performer.perform(action(ActionType.SWIPE, x1=1, y1=2, x2=3, y2=4), state)
    assert device.log[-1] == ("swipe", 1, 2, 3, 4)
    lst = element(state, "notes_list").locator
    scrolled = performer.perform(action(ActionType.SCROLL, lst, direction="backward"), state)
    assert scrolled.resolved_by == "resource_id"
    assert performer.perform(action(ActionType.SCROLL), state).ok
    sideways = performer.perform(action(ActionType.SCROLL, direction="right"), state)
    assert sideways.achieved["points"] == [972, 1200, 108, 1200]  # sağdaki içerik için parmak sola
    assert performer.perform(action(ActionType.KEY, key="ENTER"), state).ok
    assert device.log[-1] == ("press", "enter")
    device.fail.update({"press", "swipe"})
    assert performer.perform(action(ActionType.BACK), state).ok
    assert adb.calls[-1] == ("shell", "input keyevent KEYCODE_BACK")
    assert performer.perform(action(ActionType.BACKGROUND), state).ok
    assert adb.calls[-1] == ("shell", "input keyevent KEYCODE_HOME")
    assert performer.perform(action(ActionType.SWIPE, direction="up"), state).ok
    assert adb.calls[-1][1].startswith("input swipe")
    failed = performer.perform(action(ActionType.SCROLL), state)
    assert (failed.ok, failed.error_code) == (False, "ACTION_FAILED")


def test_rotate_tracks_guard_and_fallback(tmp_path: Path) -> None:
    performer, device, adb = make(tmp_path)
    state = screen()
    result = performer.perform(action(ActionType.ROTATE), state)
    assert result.achieved == {"orientation": "l", "method": "u2"}
    assert performer.guard is not None
    keys = [e.key for e in performer.guard.data.entries]
    assert keys == ["user_rotation", "accelerometer_rotation"]  # u2 değiştirmeden ÖNCE kayıt
    device.fail.add("orientation")
    fallback = performer.perform(action(ActionType.ROTATE, orientation="right"), state)
    assert fallback.achieved["method"] == "user_rotation"
    assert adb.settings[("system", "user_rotation")] == "3"
    no_guard, device2, _ = make()
    device2.fail.add("orientation")
    assert not no_guard.perform(action(ActionType.ROTATE), state).ok


def test_launch_foreground_deeplink_component() -> None:
    performer, _device, adb = make()
    state = screen()
    adb.shell_handler = lambda argv: (
        done("Status: ok\nTotalTime: 412\nWaitTime: 420\n") if argv[:2] == ["am", "start"] else None
    )
    assert performer.perform(action(ActionType.LAUNCH), state).achieved["total_time_ms"] == 412
    # Başlatıcı gibi MAIN + LAUNCHER: eylemsiz intent'te getAction() null döner (A17 sahte çökmeler).
    assert adb.calls[-1][1] == (
        "am start -W -a android.intent.action.MAIN -c android.intent.category.LAUNCHER "
        "-n com.aegis.target/.LoginActivity"
    )
    link = performer.perform(action(ActionType.OPEN_DEEP_LINK, payload="notes://open/1?x=';reboot;'"), state)
    assert link.ok
    assert adb.calls[-1][1] == (
        "am start -f 0x18000000 -a android.intent.action.VIEW "
        "-d 'notes://open/1?x='\"'\"';reboot;'\"'\"'' com.aegis.target"
    )
    extras = [{"key": "user_id", "type": "string", "value": "1"}]
    comp = performer.perform(action(ActionType.START_COMPONENT, payload=".X", extras=extras), state)
    assert comp.ok
    assert adb.calls[-1][1] == "am start -f 0x18000000 -n com.aegis.target/.X --es user_id 1"
    bad = performer.perform(
        action(
            ActionType.START_COMPONENT, component=".X", extras=[{"key": "n", "type": "int", "value": 2**31}]
        ),
        state,
    )
    assert not bad.ok  # aralık dışı tam sayı cihaza hiç gönderilmez
    assert not performer.perform(action(ActionType.START_COMPONENT, kind="nope", component=".X"), state).ok
    assert not performer.perform(action(ActionType.START_COMPONENT), state).ok
    assert not performer.perform(action(ActionType.OPEN_DEEP_LINK), state).ok
    assert performer.perform(action(ActionType.FOREGROUND), state).ok
    assert adb.calls[-1][1].startswith("monkey -p com.aegis.target")
    adb.shell_handler = lambda argv: done("No activities found to run") if argv[0] == "monkey" else None
    assert performer.perform(action(ActionType.FOREGROUND), state).ok
    assert adb.calls[-1][1] == (
        "am start -a android.intent.action.MAIN -c android.intent.category.LAUNCHER "
        "-n com.aegis.target/.LoginActivity"
    )
    adb.shell_handler = lambda argv: (
        done("Error: Activity not started") if argv[:2] == ["am", "start"] else None
    )
    assert not performer.perform(action(ActionType.LAUNCH), state).ok


def test_launch_follows_an_app_that_changed_its_launcher_icon() -> None:
    """F-Droid'in "hesap makinesi olarak gizle" ayarı: manifest'teki başlatıcı kapanır, başkası açılır."""
    performer, _device, adb = make()
    current = [".CalculatorActivity"]
    started: list[str] = []

    def shell(argv: list[str]) -> CompletedCommand | None:
        if argv[:2] == ["am", "start"]:
            started.append(argv[-1])
            if argv[-1] == f"{PKG}/{current[0]}":
                return done("Status: ok\nTotalTime: 300\n")
            return CompletedCommand((), 1, "Starting: Intent\n", "Error: Activity class does not exist.", 0.1)
        if argv[:3] == ["cmd", "package", "query-activities"]:
            head = "1 activities found:\n  Activity #0:\n    priority=0 match=0x108000\n"
            return done(f"{head}    {PKG}/{current[0]}\n")
        return None

    adb.shell_handler = shell
    assert performer.launch()["achieved"]["total_time_ms"] == 300
    assert started == [f"{PKG}/.LoginActivity", f"{PKG}/.CalculatorActivity"]
    performer.launch()
    assert len(started) == 3  # yeni başlatıcı hatırlanır
    current[0] = ".Gone"
    adb.shell_handler = lambda argv: (
        done("Error: Activity class does not exist.")
        if argv[:2] == ["am", "start"]
        else done("No activities found")
    )
    with pytest.raises(DriverError, match="does not exist"):
        performer.launch()


@pytest.mark.parametrize(
    "why",
    [
        "intent has been delivered to currently running top-most instance.",  # ölçüldü: 52071667722
        "its current task has been brought to the front",
    ],
)
@pytest.mark.parametrize(("pids", "starts"), [("", 2), ("4242", 1)], ids=["surec-olu", "surec-yasiyor"])
def test_dead_app_under_a_foreign_screen_is_started_afresh(pids: str, starts: int, why: str) -> None:
    """Kör tur (Cairn): görevin üstünde Health Connect ekranı varken `am start` yalnızca o ekranı öne
    getiriyordu; ölü uygulama 15 denemede açılmadı."""
    performer, _device, adb = make()
    calls: list[list[str]] = []

    def shell(argv: list[str]) -> CompletedCommand | None:
        if argv[0] == "pidof":
            return done(pids, rc=0 if pids else 1)
        if argv[:2] != ["am", "start"]:
            return None
        calls.append(argv)
        if "--activity-clear-task" in argv:
            return done("Status: ok\nTotalTime: 250\n")
        warning = f"Warning: Activity not started, {why}\n"
        return done(f"{warning}Status: ok\nTotalTime: 0\n")

    adb.shell_handler = shell
    achieved = performer.launch()["achieved"]
    assert len(calls) == starts
    assert achieved["total_time_ms"] == (250 if starts == 2 else 0)


def test_failed_trim_memory_reports_the_reason_not_the_stack() -> None:
    performer, _device, adb = make()
    error = "java.lang.IllegalArgumentException: Unable to set it"
    trace = f"Exception occurred while executing\n{error}\n\tat a.b(C.java:1)"
    adb.shell_handler = lambda argv: done(trace, rc=255) if "send-trim-memory" in argv else None
    result = performer.perform(action(ActionType.SYSTEM, command="trim_memory"), screen())
    assert not result.ok
    assert "at a.b" not in (result.error_detail or "")
    assert "IllegalArgumentException: Unable to set it" in (result.error_detail or "")


def test_launch_without_launcher_and_reset_wait() -> None:
    performer, _device, adb = make()
    performer.app = AppTarget(PKG, None)
    assert performer.launch() == {}
    assert adb.calls[-1][1].startswith("monkey")
    adb.shell_handler = lambda argv: done("No activities found") if argv[0] == "monkey" else None
    assert not performer.perform(action(ActionType.FOREGROUND), screen()).ok
    # A17 körlemesine tur: başlatıcısız uygulama (yalnızca hızlı ayar kutucuğu) araç hatası değil.
    adb.shell_handler = lambda argv: (
        done("** No activities found to run, monkey aborted.", rc=252) if argv[0] == "monkey" else None
    )
    with pytest.raises(NotLaunchable):
        performer.launch()
    adb.shell_handler = lambda argv: done("Error: monkey çöktü", rc=1) if argv[0] == "monkey" else None
    with pytest.raises(DriverError) as raised:
        performer.launch()
    assert not isinstance(raised.value, NotLaunchable)
    adb.shell_handler = None
    assert not performer.perform(action(ActionType.RESET), screen()).ok
    seen: list[str] = []
    performer.on_reset = lambda a: seen.append(a.params["level"])
    assert performer.perform(action(ActionType.RESET, level="restart"), screen()).ok
    assert seen == ["restart"]
    clock = performer.clock
    before = clock.now()
    performer.perform(action(ActionType.WAIT, ms=1500), screen())
    assert clock.now() - before == pytest.approx(1.5)


def test_rapid_tap_measures_intervals() -> None:
    performer, device, _adb = make()
    state = screen()
    target = element(state, "com.aegis.target:id/login_button").locator
    result = performer.perform(action(ActionType.RAPID_TAP, target, count=5, interval_ms=10), state)
    assert result.ok
    achieved = result.achieved
    assert achieved["count"] == 5
    assert len(achieved["intervals_ms"]) == 4
    assert all(i >= 9 for i in achieved["intervals_ms"])
    assert achieved["mean_interval_ms"] >= 9
    assert sum(1 for e in device.log if e[0] == "click") == 5


def _bursts(answer: CompletedCommand) -> tuple[ActionResult, list[str], int]:
    performer, device, adb = make()
    scripts: list[str] = []

    def shell(argv: list[str]) -> CompletedCommand | None:
        if argv[:2] != ["sh", "-c"]:
            return None
        scripts.append(argv[2])
        return answer

    adb.shell_handler = shell
    state = screen()
    target = element(state, "com.aegis.target:id/login_button").locator
    result = performer.perform(action(ActionType.RAPID_TAP, target, count=3, interval_ms=10), state)
    return result, scripts, sum(1 for e in device.log if e[0] == "click")


def test_rapid_tap_runs_in_the_device_shell_and_uses_its_clock() -> None:
    result, scripts, clicks = _bursts(done("T1798079931.950000\nT1798079932.040000\nT1798079932.150000\n"))
    assert result.ok
    assert result.achieved["method"] == "device_shell"
    assert result.achieved["intervals_ms"] == [90, 110]
    assert result.achieved["mean_interval_ms"] == 100
    assert clicks == 0
    assert "-lt 3 ]" in scripts[0]
    assert "cmd input tap " in scripts[0]
    assert "${n%.*}" in scripts[0]


def test_rapid_tap_reports_only_the_taps_that_happened() -> None:
    result, _, clicks = _bursts(CompletedCommand((), 8, "T5.000000\nT5.100000\n", "", 0.2))
    assert result.achieved["count"] == 2
    assert clicks == 0  # başlamış diziye u2 ile dokunuş eklenmez


@pytest.mark.parametrize("rc", [9, 8])  # 9: Android 11 ve öncesi, 8: ilk giriş reddedildi
def test_rapid_tap_falls_back_when_the_shell_cannot_tap(rc: int) -> None:
    result, scripts, clicks = _bursts(CompletedCommand((), rc, "", "", 0.0))
    assert "-ge 31 ]" in scripts[0]
    assert '[ -z "$r" ]' in scripts[0]  # Android 11 "No shell command implementation." yazıp 0 döner
    assert result.ok
    assert result.achieved["method"] == "u2_loop"
    assert result.achieved["count"] == clicks == 3


def test_unsupported_and_helpers() -> None:
    performer, _, _ = make()
    del performer.handlers[ActionType.WAIT]
    result = performer.perform(action(ActionType.WAIT), screen())
    assert result.error_code == "UNSUPPORTED"
    assert parse_total_time("TotalTime: 77\n") == 77
    assert parse_total_time("") is None
    assert keyboard_shown("mInputShown=true")
    assert not keyboard_shown("mInputShown=false")
    # API 30: IME görünümü bayrağı bayat kalır; yönetici durumu esas alınır.
    assert not keyboard_shown("  mInputShown=false\n  mIsInputViewShown=true mStatusIcon=0")
    assert keyboard_shown("mIsInputViewShown=true")  # mInputShown hiç yoksa yedek
    assert summarize_text("kısa") == "kısa"
