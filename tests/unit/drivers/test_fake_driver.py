from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from aegis.core.clock import FakeClock
from aegis.core.errors import AppNotRunning
from aegis.core.models import (
    Action,
    ActionType,
    Capability,
    DeviceEventType,
    Locator,
    Platform,
    ResetLevel,
    TargetSpec,
)
from aegis.drivers.fake.app_model import FakeAppModel
from aegis.drivers.fake.driver import FakeDriver

TARGET = TargetSpec(artifact_path=Path("m.yaml"), platform=Platform.FAKE)
MODEL = FakeAppModel.model_validate(
    {
        "app_id": "com.t",
        "start": "home",
        "screens": {
            "home": {
                "window": ".Main",
                "elements": [
                    {"id": "open", "type": "button", "text": "Open", "goto": "form"},
                    {"id": "label", "type": "text", "text": "hi"},
                    {"id": "boom", "type": "button", "text": "Boom"},
                    {"id": "slow", "type": "button"},
                ],
            },
            "form": {
                "leak_kb": 100,
                "elements": [
                    {"id": "name", "type": "input"},
                    {"id": "pin", "type": "input", "password": True},
                    {"id": "save", "type": "button", "goto": "home"},
                ],
            },
        },
        "bugs": [
            {
                "id": "R",
                "when": {"screen": "form", "rotate": True},
                "then": "crash_managed",
                "exception": "java.lang.IllegalStateException",
                "message": "detached",
            },
            {
                "id": "L",
                "when": {"screen": "form", "input": {"element": "name", "length_gt": 10}},
                "then": "crash_native",
            },
            {
                "id": "C",
                "when": {"screen": "form", "input": {"element": "name", "contains": "'"}},
                "then": "process_died",
            },
            {
                "id": "D",
                "when": {"screen": "form", "rapid_tap": {"element": "save", "count_gt": 3}},
                "then": "duplicate_request",
                "endpoint": "POST /notes",
            },
            {"id": "B", "when": {"screen": "home", "tap": "boom"}, "then": "oom_kill"},
            {"id": "A", "when": {"screen": "home", "tap": "slow"}, "then": "anr"},
            {"id": "G", "when": {"screen": "form", "background": True}, "then": "crash_managed"},
            {
                "id": "V",
                "when": {"screen": "form", "visit_count_gt": 2},
                "then": "crash_managed",
                "exception": "java.lang.OutOfMemoryError",
            },
        ],
        "deep_links": {"app://form": "form"},
        "components": {"com.t.FormActivity": "form"},
        "telemetry": {"base_kb": 1000, "per_action_kb": 10},
        "action_cost_ms": 100,
        "launch_cost_ms": 500,
    }
)


def act(kind: ActionType, target: str | None = None, payload: str | None = None, **params: Any) -> Action:
    loc = (
        Locator(
            resource_id=target,
            class_name="x",
            structural_path="",
            bounds={"x1": 0, "y1": 0, "x2": 1, "y2": 1},
        )
        if target
        else None
    )
    return Action(action_id="A1", type=kind, target=loc, payload=payload, params=params, origin="explorer")


@pytest.fixture
def driver() -> FakeDriver:
    d = FakeDriver(MODEL, FakeClock())
    info = d.setup(TARGET, None)
    assert info.app_id == "com.t"
    assert info.declared_screens == (".Main", "form")
    d.launch()
    return d


def test_launch_and_screen(driver: FakeDriver) -> None:
    screen = driver.get_screen()
    assert screen.is_target_app
    assert screen.window_name == ".Main"
    assert [e.element_id for e in screen.elements] == ["home/open", "home/label", "home/boom", "home/slow"]
    assert screen.elements[0].clickable
    assert not screen.elements[1].clickable
    assert driver.clock.now() == pytest.approx(0.5)
    assert driver.collect_telemetry().pid == 1000


def test_launch_requires_setup() -> None:
    with pytest.raises(AppNotRunning):
        FakeDriver(MODEL, FakeClock()).launch()


def test_navigation_and_back(driver: FakeDriver) -> None:
    home_hash = driver.get_screen().screen_hash
    result = driver.perform(act(ActionType.TAP, "open"))
    assert result.ok
    assert result.resolved_by == "resource_id"
    assert result.ended_at - result.started_at == pytest.approx(0.1)
    assert driver.get_screen().window_name == "form"
    driver.perform(act(ActionType.BACK))
    assert driver.get_screen().screen_hash == home_hash
    driver.perform(act(ActionType.BACK))  # kök ekranda BACK → başlatıcı
    assert not driver.get_screen().is_target_app
    assert driver.collect_telemetry().process_alive
    assert driver.perform(act(ActionType.BACK)).ok  # başlatıcıda BACK zararsız
    assert driver.perform(act(ActionType.FOREGROUND)).ok
    assert driver.get_screen().is_target_app


def test_rotate_crash_kills_process(driver: FakeDriver) -> None:
    driver.perform(act(ActionType.TAP, "open"))
    result = driver.perform(act(ActionType.ROTATE))
    assert result.ok
    events = driver.drain_events()
    assert [e.type for e in events] == [DeviceEventType.CRASH_MANAGED]
    assert "java.lang.IllegalStateException: detached" in events[0].raw
    assert "com.t.FormScreen.onConfigurationChanged" in events[0].raw
    assert events[0].metadata["bug_id"] == "R"
    assert driver.drain_events() == []  # boşaltıldı
    telemetry = driver.collect_telemetry()
    assert not telemetry.process_alive
    assert telemetry.pid is None
    assert telemetry.memory_kb is None
    assert driver.perform(act(ActionType.FOREGROUND)).error_code == "APP_NOT_RUNNING"
    assert driver.perform(act(ActionType.TAP, "open")).error_code == "APP_NOT_RUNNING"
    driver.launch()
    assert driver.collect_telemetry().pid == 1001


def test_rotation_swaps_screen_size(driver: FakeDriver) -> None:
    w, h = driver.device_info().screen_width, driver.device_info().screen_height
    result = driver.perform(act(ActionType.ROTATE))
    assert result.achieved == {"orientation": "landscape"}
    assert (driver.device_info().screen_width, driver.device_info().screen_height) == (h, w)


def test_input_triggers(driver: FakeDriver) -> None:
    driver.perform(act(ActionType.TAP, "open"))
    ok = driver.perform(act(ActionType.INPUT_TEXT, "name", "short"))
    assert ok.text_after == "short"
    assert driver.get_screen().elements[0].text == "short"
    assert driver.perform(act(ActionType.CLEAR_TEXT, "name")).text_after == ""
    driver.perform(act(ActionType.INPUT_TEXT, "name", "x" * 11))
    assert [e.type for e in driver.drain_events()] == [DeviceEventType.CRASH_NATIVE]
    driver.launch()
    driver.perform(act(ActionType.TAP, "open"))
    driver.perform(act(ActionType.INPUT_TEXT, "name", "a'b"))
    assert [e.type for e in driver.drain_events()] == [DeviceEventType.PROCESS_DIED]


def test_rapid_tap_records_duplicate_request(driver: FakeDriver) -> None:
    driver.perform(act(ActionType.TAP, "open"))
    before = driver.clock.now()
    result = driver.perform(act(ActionType.RAPID_TAP, "save", count=5, interval_ms=50))
    assert result.achieved == {"count": 5, "intervals_ms": [50, 50, 50, 50]}
    assert driver.clock.now() - before == pytest.approx(0.1 + 0.2)
    assert [(r.endpoint, r.count) for r in driver.network_log] == [("POST /notes", 5)]
    assert driver.drain_events() == []  # ağ olayı cihaz olayı değil
    assert driver.get_screen().window_name == ".Main"  # save → home


def test_tap_bugs_anr_and_oom(driver: FakeDriver) -> None:
    driver.perform(act(ActionType.TAP, "slow"))
    assert [e.type for e in driver.drain_events()] == [DeviceEventType.ANR]
    assert driver.collect_telemetry().process_alive  # ANR süreci öldürmez
    driver.perform(act(ActionType.TAP, "label"))  # tıklanamaz öğe: hata yok
    driver.perform(act(ActionType.TAP, "boom"))
    assert [e.type for e in driver.drain_events()] == [DeviceEventType.OOM_KILL]
    assert not driver.collect_telemetry().process_alive


def test_background_and_visit_count_bugs(driver: FakeDriver) -> None:
    driver.perform(act(ActionType.TAP, "open"))
    driver.perform(act(ActionType.BACKGROUND, duration_ms=1000))
    assert [e.metadata["bug_id"] for e in driver.drain_events()] == ["G"]
    driver.launch()
    for _ in range(3):
        driver.perform(act(ActionType.TAP, "open"))
        driver.perform(act(ActionType.BACK))
    assert [e.metadata["bug_id"] for e in driver.drain_events()] == ["V"]


def test_resolution_and_errors(driver: FakeDriver) -> None:
    by_text = Action(
        action_id="A",
        type=ActionType.TAP,
        origin="explorer",
        target=Locator(
            text="Open", class_name="x", structural_path="9", bounds={"x1": 0, "y1": 0, "x2": 1, "y2": 1}
        ),
    )
    assert driver.perform(by_text).ok
    by_path = Action(
        action_id="A",
        type=ActionType.TAP,
        origin="explorer",
        target=Locator(class_name="x", structural_path="0/2", bounds={"x1": 0, "y1": 0, "x2": 1, "y2": 1}),
    )
    assert driver.perform(by_path).ok  # form ekranında 0/2 = save → home
    assert driver.perform(act(ActionType.TAP, "missing")).error_code == "ELEMENT_NOT_FOUND"
    assert driver.perform(act(ActionType.TAP)).error_code == "NO_TARGET"
    assert driver.perform(act(ActionType.INPUT_TEXT, "open", "x")).error_code == "NOT_EDITABLE"


def test_misc_actions(driver: FakeDriver, tmp_path: Path) -> None:
    for kind in (ActionType.SWIPE, ActionType.SCROLL, ActionType.KEY, ActionType.LAUNCH):
        assert driver.perform(act(kind)).ok
    t = driver.clock.now()
    driver.perform(act(ActionType.WAIT, ms=2000))
    assert driver.clock.now() - t == pytest.approx(2.1)
    assert driver.perform(act(ActionType.OPEN_DEEP_LINK, payload="app://form?id=1")).ok
    assert driver.get_screen().window_name == "form"
    assert driver.perform(act(ActionType.OPEN_DEEP_LINK, payload="other://x")).error_code == "NO_HANDLER"
    driver.teardown()
    assert driver.perform(act(ActionType.START_COMPONENT, payload="com.t.FormActivity")).ok  # süreç başlatır
    assert driver.get_screen().window_name == "form"
    shot = driver.capture_screenshot(tmp_path / "s" / "x.png")
    assert shot.read_bytes().startswith(b"\x89PNG")


def test_reset_levels(driver: FakeDriver) -> None:
    driver.perform(act(ActionType.TAP, "open"))
    driver.perform(act(ActionType.INPUT_TEXT, "name", "kept"))
    driver.reset_app_state(ResetLevel.RESTART)
    assert driver.get_screen().window_name == ".Main"
    driver.perform(act(ActionType.TAP, "open"))
    assert driver.get_screen().elements[0].text == "kept"  # RESTART veriyi korur
    assert driver.perform(act(ActionType.RESET, level="clear_data")).ok
    driver.perform(act(ActionType.TAP, "open"))
    assert driver.get_screen().elements[0].text == ""


def test_telemetry_curve_and_leak(driver: FakeDriver) -> None:
    driver.perform(act(ActionType.TAP, "open"))
    snap = driver.collect_telemetry()
    assert snap.memory_kb == 1000 + 10 * 1 + 100
    assert snap.metrics["leak_kb"] == 100.0


def test_watch_strings_on_password_input(driver: FakeDriver) -> None:
    driver.watch_strings(("AGC-1",))
    driver.perform(act(ActionType.TAP, "open"))
    driver.perform(act(ActionType.INPUT_TEXT, "pin", "x AGC-1"))
    events = driver.drain_events()
    assert [e.type for e in events] == [DeviceEventType.LOG_MATCH]
    assert events[0].metadata == {"match": "AGC-1"}


def test_capabilities_and_teardown(driver: FakeDriver) -> None:
    caps = driver.capabilities()
    assert Capability.ROTATE in caps
    assert Capability.CRASH_EVENTS in caps
    assert Capability.NETWORK_PROXY not in caps
    assert not driver.preflight().blocked
    driver.teardown()
    driver.teardown()
    assert driver.torn_down
    assert not driver.get_screen().is_target_app
