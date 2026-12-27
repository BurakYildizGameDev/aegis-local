"""iOS sürücüsünün akışı sahte simctl ve WebDriverAgent ile (ADR 0052)."""

from __future__ import annotations

import base64
import json
import plistlib
import threading
import time
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest

from aegis.core.clock import FakeClock
from aegis.core.config import RunConfig
from aegis.core.errors import DriverError, DriverTimeout
from aegis.core.models import (
    Action,
    ActionResult,
    ActionType,
    DeviceEventType,
    NetworkMode,
    NetworkSpec,
    Platform,
    ResetLevel,
    TargetSpec,
)
from aegis.drivers.base import UNSUPPORTED
from aegis.drivers.ios import driver as module
from aegis.drivers.ios.driver import IosDriver
from aegis.drivers.ios.logs import LogLine, LogStream
from aegis.drivers.ios.simctl import Output, Simctl
from aegis.drivers.ios.wda import SPRINGBOARD, WdaClient, WdaError

from .test_ios_parts import RUNTIMES, SAMPLE, STDERR, make_app, node, screen

APP = "test.app"
HOME = screen(
    node("TextField", (20, 100, 340, 40), rawIdentifier="not", placeholderValue="Not"),
    node("Button", (20, 200, 340, 30), rawIdentifier="kaydet", label="Kaydet"),
)


class FakePhone:
    """Simülatörün sahtesi: simctl çağrılarını ve WebDriverAgent isteklerini aynı durumdan yanıtlar."""

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.requests: list[tuple[str, Any]] = []
        self.pid = 100
        self.alive: set[int] = set()
        self.front = APP
        self.source: dict[str, Any] = HOME
        self.alert = ""
        self.value: Any = None
        self.focus: list[str] = ["E1"]  # sırayla bildirilen odaklar; sonuncusu kalır
        self.boxes: dict[str, Any] = {}
        self.sample = ""
        self.slow_home = self.leaving = 0  # ana ekran bu kadar sorgudan sonra öne gelir

    def run(self, argv: Sequence[str], timeout_s: float, env: Mapping[str, str] | None) -> Output:
        text = " ".join(argv).removeprefix("xcrun simctl ")
        self.calls.append(text)
        if "runtimes" in text:
            return Output(0, json.dumps(RUNTIMES))
        if text.startswith("create"):
            return Output(0, "UDID-1\n")
        if text.startswith("launch"):
            self.pid += 1
            self.alive = {self.pid}
            return Output(0, f"{argv[-1]}: {self.pid}\n")
        if text.startswith("ps"):
            return Output(0, "208208   0:02.57\n")
        if text.startswith("sample"):
            return Output(0, self.sample)
        return Output(0, "")

    def request(
        self, client: WdaClient, method: str, path: str, body: Any = None, timeout: Any = None
    ) -> Any:
        if path == "/session":
            client.session = "S"
        path = path.removeprefix("/session/S")
        self.requests.append((path, body))
        if path == "/wda/homescreen":
            self.leaving = self.slow_home
            self.front = APP if self.leaving else SPRINGBOARD
        if path == "/wda/activeAppInfo":
            if self.leaving:
                self.leaving -= 1
                self.front = APP if self.leaving else SPRINGBOARD
            return {"bundleId": self.front, "pid": self.pid if self.front == APP else 1}
        if path.startswith("/source"):
            return self.source
        if path == "/screenshot":
            return base64.b64encode(b"\x89PNG").decode()
        if path == "/element/active":
            return {"ELEMENT": self.focus.pop(0) if len(self.focus) > 1 else self.focus[0]}
        if path.endswith("/rect"):
            return self.boxes.get(path.split("/")[2])
        if path.endswith("/attribute/value"):
            if isinstance(self.value, Exception):
                raise self.value
            return self.value
        if path == "/alert/text":
            if not self.alert:
                raise WdaError("no such alert", "")
            return self.alert
        if path == "/alert/accept":
            self.alert, self.front = "", APP
        return None

    def paths(self) -> list[str]:
        return [path for path, _ in self.requests]


class FakeLog(LogStream):
    def __init__(self, *_: str) -> None:
        self.lines: list[LogLine] = []
        self.running = False

    def start(self) -> None:
        self.running = True

    @property
    def alive(self) -> bool:
        return self.running

    def drain(self) -> list[LogLine]:
        lines, self.lines = self.lines, []
        return lines

    def stop(self) -> None:
        self.running = False


@pytest.fixture
def phone(monkeypatch: pytest.MonkeyPatch) -> FakePhone:
    fake = FakePhone()
    monkeypatch.setattr(
        WdaClient, "request", lambda self, m, p, body=None, timeout_s=None: fake.request(self, m, p, body)
    )
    return fake


@pytest.fixture
def driver(phone: FakePhone, tmp_path: Path) -> Iterator[IosDriver]:
    make_app(tmp_path / "wda" / "WebDriverAgentRunner-Runner.app", CFBundleIdentifier="wda")
    app = make_app(tmp_path / "Notlar.app", CFBundleExecutable="Deney")
    config = RunConfig.model_validate(
        {"platform": {"ios": {"wda_path": str(tmp_path / "wda"), "crash_report_wait_s": 2}}}
    )
    (tmp_path / "kosu").mkdir()
    subject = IosDriver(
        config,
        FakeClock(),
        tmp_path / "kosu",
        "K1",
        simctl=Simctl(phone.run),
        alive=lambda pid: pid in phone.alive,
        reports=tmp_path / "raporlar",
        log_factory=FakeLog,
    )
    subject.setup(TargetSpec(artifact_path=app, platform=Platform.IOS), None)
    subject.launch()
    yield subject
    subject.teardown()


def act(driver: IosDriver, kind: ActionType, target: str | None = None, **more: Any) -> ActionResult:
    elements = driver.get_screen().elements
    locator = next((e.locator for e in elements if e.locator.resource_id == target), None)
    return driver.perform(
        Action.model_validate(
            {"action_id": "A", "type": kind, "target": locator, "origin": "explorer", **more}
        )
    )


def log(driver: IosDriver) -> FakeLog:
    assert isinstance(driver._log, FakeLog)
    return driver._log


# ------------------------------------------------------------------ yaşam döngüsü
def test_own_simulator_is_created_and_deleted(driver: IosDriver, phone: FakePhone, tmp_path: Path) -> None:
    record = tmp_path / "kosu" / module.SIMULATOR_RECORD
    assert json.loads(record.read_text(encoding="utf-8"))["udid"] == "UDID-1"
    assert "create aegis-K1 pro-26.2 com.apple.CoreSimulator.SimRuntime.iOS-26-2" in phone.calls
    assert "privacy UDID-1 grant all test.app" in phone.calls
    driver.teardown()
    driver.teardown()
    assert phone.calls.count("delete UDID-1") == 1
    assert not record.exists()


def test_chosen_simulator_is_kept(phone: FakePhone, tmp_path: Path) -> None:
    make_app(tmp_path / "WebDriverAgentRunner-Runner.app", CFBundleIdentifier="wda")
    config = RunConfig.model_validate(
        {"platform": {"ios": {"simulator": "BENIM", "wda_path": str(tmp_path)}}}
    )
    subject = IosDriver(
        config,
        FakeClock(),
        tmp_path,
        "K",
        simctl=Simctl(phone.run),
        alive=lambda _: True,
        log_factory=FakeLog,
    )
    app = make_app(tmp_path / "Notlar.app")
    subject.setup(TargetSpec(artifact_path=app, platform=Platform.IOS), None)
    subject.teardown()
    assert not [c for c in phone.calls if c.startswith(("create", "delete", "shutdown"))]
    assert phone.calls[-1] == "uninstall BENIM test.app"


def test_network_capture_is_refused(driver: IosDriver, tmp_path: Path) -> None:
    spec = NetworkSpec(mode=NetworkMode.SYSTEM_PROXY, proxy_host="127.0.0.1", proxy_port=1)
    with pytest.raises(DriverError, match="ağ yakalama"):
        driver.setup(TargetSpec(artifact_path=tmp_path, platform=Platform.IOS), spec)


def test_clear_data_reinstalls_and_is_not_a_crash(driver: IosDriver, phone: FakePhone) -> None:
    phone.calls.clear()
    driver.reset_app_state(ResetLevel.CLEAR_DATA)
    verbs = [call.split()[0] for call in phone.calls]
    assert verbs == ["terminate", "uninstall", "keychain", "install", "privacy", "launch"]
    assert driver.drain_events() == []
    with pytest.raises(DriverError):
        driver.reset_app_state(ResetLevel.SNAPSHOT)


# ------------------------------------------------------------------ gözlem
def test_screen_and_telemetry(driver: IosDriver, tmp_path: Path) -> None:
    state = driver.get_screen()
    assert state.is_target_app
    assert [e.locator.resource_id for e in state.elements] == ["not", "kaydet"]
    assert driver.screen_size() == (402, 874)
    telemetry = driver.collect_telemetry()
    assert (telemetry.process_alive, telemetry.in_foreground, telemetry.memory_kb) == (True, True, 208208)
    assert driver.capture_screenshot(tmp_path / "a" / "b.png").read_bytes() == b"\x89PNG"


def test_system_prompt_is_accepted_and_reported(driver: IosDriver, phone: FakePhone) -> None:
    phone.front, phone.alert = SPRINGBOARD, "Open in “Deney”?"
    assert driver.get_screen().is_target_app
    events = driver.drain_events()
    assert [e.type for e in events] == [DeviceEventType.SYSTEM_DIALOG]
    assert "Open in" in events[0].metadata["message"]


def test_home_screen_is_left_alone(driver: IosDriver, phone: FakePhone) -> None:
    phone.front = SPRINGBOARD
    phone.requests.clear()
    home = driver.get_screen()
    assert not home.is_target_app
    assert home.tree_available  # kör ekran sayılıp ekran görüntüsü alınmaz
    assert "/alert/accept" not in phone.paths()
    assert not [p for p in phone.paths() if p.startswith("/source")]  # ağacı kullanılmaz ve yavaştır


def test_data_folder_is_asked_once_per_installation(
    driver: IosDriver, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[Path] = []

    def data_dir(self: Simctl, bundle_id: str) -> Path:
        asked.append(tmp_path / f"veri{len(asked)}")
        asked[-1].mkdir()
        (asked[-1] / "a.txt").write_text("AGC-1", encoding="utf-8")
        return asked[-1]

    monkeypatch.setattr(Simctl, "data_dir", data_dir)
    for _ in range(3):
        assert len(driver.scan_storage(("AGC-1",)).hits) == 1
    assert len(asked) == 1
    driver.reset_app_state(ResetLevel.CLEAR_DATA)  # yeniden kurulum klasörü değiştirir
    driver.scan_storage(("AGC-1",))
    assert len(asked) == 2
    (asked[-1] / "a.txt").unlink()
    asked[-1].rmdir()
    assert len(driver.scan_storage(("AGC-1",)).hits) == 1  # kaybolan klasör yeniden sorulur
    assert len(asked) == 3


def test_app_started_by_the_system_is_adopted(driver: IosDriver, phone: FakePhone) -> None:
    phone.alive = set()
    driver.drain_events()
    phone.pid, phone.alive = 900, {900}
    driver.get_screen()
    assert driver.collect_telemetry().pid == 900


# ------------------------------------------------------------------ çökme ve donma
def test_exception_is_one_managed_crash(driver: IosDriver, phone: FakePhone) -> None:
    driver._stream_path("err").write_text(STDERR, encoding="utf-8", newline="\n")
    phone.alive = set()
    events = driver.drain_events()
    assert [e.type for e in events] == [DeviceEventType.CRASH_MANAGED]
    assert events[0].pid == phone.pid
    assert driver.drain_events() == []
    assert not driver.collect_telemetry().process_alive


def test_error_output_that_arrives_late_is_still_read(
    driver: IosDriver, phone: FakePhone, monkeypatch: pytest.MonkeyPatch
) -> None:
    parts = ["", "", STDERR]
    monkeypatch.setattr(driver, "_tail", lambda kind: parts.pop(0))
    phone.alive = set()
    assert [e.type for e in driver.drain_events()] == [DeviceEventType.CRASH_MANAGED]


def test_missing_report_falls_back_to_the_signal(driver: IosDriver, phone: FakePhone) -> None:
    text = f"[app<{APP}>:{phone.pid}] Process exited: <x| status:<y| domain:signal(2) code:SIGSEGV(11)>>."
    log(driver).lines = [LogLine(0.0, 1, "", text, system=True)]
    phone.alive = set()
    event = driver.drain_events()[0]
    assert event.type is DeviceEventType.CRASH_NATIVE
    assert event.metadata["signal"] == "SIGSEGV"


def test_outside_kill_is_not_waited_for(driver: IosDriver, phone: FakePhone) -> None:
    text = f"[app<{APP}>:{phone.pid}] Process exited: <x| status:<y| domain:signal(2) code:SIGKILL(9)>>."
    log(driver).lines = [LogLine(0.0, 1, "", text, system=True)]
    phone.alive = set()
    before = driver.now()
    event = driver.drain_events()[0]
    assert event.type is DeviceEventType.PROCESS_DIED
    assert event.metadata["exit_reason"] == "SIGNAL_SIGKILL"
    assert driver.now() == before


def test_unreadable_screen_with_a_busy_main_thread_is_a_hang(
    driver: IosDriver, phone: FakePhone, monkeypatch: pytest.MonkeyPatch
) -> None:
    driver.get_screen()
    phone.sample = SAMPLE.format(leaf="-[Ekran donma]", module="Deney")

    def slow(self: WdaClient, timeout_s: float | None = None) -> dict[str, Any]:
        raise DriverTimeout("yanıt yok")

    monkeypatch.setattr(WdaClient, "source", slow)
    monkeypatch.setattr(module, "SLOW_TREE_S", 0.0)
    assert not driver.get_screen().tree_available
    driver.get_screen()
    events = driver.drain_events()
    assert [e.type for e in events] == [DeviceEventType.ANR]  # aynı donma bir kez
    assert "Deney!-[Ekran donma]" in events[0].raw


def test_empty_screen_with_an_idle_main_thread_is_not_a_hang(
    driver: IosDriver, phone: FakePhone, monkeypatch: pytest.MonkeyPatch
) -> None:
    phone.source = screen()
    phone.sample = SAMPLE.format(leaf="__CFRunLoopServiceMachPort", module="CoreFoundation")
    monkeypatch.setattr(module, "SLOW_TREE_S", 0.0)
    assert not driver.get_screen().tree_available
    assert driver.drain_events() == []


def test_hang_that_ends_before_the_answer_is_still_reported(
    driver: IosDriver, phone: FakePhone, monkeypatch: pytest.MonkeyPatch
) -> None:
    phone.sample = SAMPLE.format(leaf="-[Ekran donma]", module="Deney")
    monkeypatch.setattr(module, "SLOW_TREE_S", 0.0)
    assert driver.get_screen().tree_available
    assert [e.type for e in driver.drain_events()] == [DeviceEventType.ANR]
    assert driver.drain_notices()[-1]["main_thread"] == "busy"


@pytest.mark.parametrize(("second", "hang"), [("layout", True), ("animasyon", False), (None, False)])
def test_system_code_alone_is_a_hang_only_if_it_stays_there(
    driver: IosDriver, phone: FakePhone, monkeypatch: pytest.MonkeyPatch, second: str | None, hang: bool
) -> None:
    """Yavaş Mac'te döndürme animasyonu tek örnekte donma sanılmıştı. `None`: okuma önce biter."""
    leaves = ["layout", *([second] if second else [])]
    taken, both = [], threading.Event()
    run = phone.run

    def sampled(argv: Sequence[str], timeout_s: float, env: Mapping[str, str] | None) -> Output:
        if "sample" not in argv[0]:
            return run(argv, timeout_s, env)
        if second is None:
            both.set()
            time.sleep(0.2)
        leaf = leaves[len(taken)]
        taken.append(leaf)
        if len(taken) == 2:
            both.set()
        return Output(0, SAMPLE.format(leaf=leaf, module="UIKitCore"))

    def slow(self: WdaClient, timeout_s: float | None = None) -> dict[str, Any]:
        assert both.wait(10)
        return HOME

    driver.get_screen()
    driver.drain_events()
    monkeypatch.setattr(driver.simctl, "run", sampled)
    monkeypatch.setattr(WdaClient, "source", slow)
    monkeypatch.setattr(module, "SLOW_TREE_S", 0.0)
    driver.get_screen()
    assert [e.type for e in driver.drain_events()] == ([DeviceEventType.ANR] if hang else [])
    assert driver.drain_notices()[-1]["main_thread"] == ("busy" if hang else "system code, once")


def test_stale_view_of_the_old_process_is_waited_out(
    driver: IosDriver, phone: FakePhone, monkeypatch: pytest.MonkeyPatch
) -> None:
    answers = 2

    def source(self: WdaClient, timeout_s: float | None = None) -> dict[str, Any]:
        nonlocal answers
        answers -= 1
        if answers >= 0:
            raise WdaError("stale element reference", "Application test.app is not running")
        return HOME

    monkeypatch.setattr(WdaClient, "source", source)
    assert driver.get_screen().is_target_app
    answers = 1000
    with pytest.raises(WdaError):  # süreç yaşıyor ama ekran hiç okunamıyor: gizlenmez
        driver.get_screen()


def test_dead_app_is_not_shown_as_the_foreground(driver: IosDriver, phone: FakePhone) -> None:
    phone.alive = set()  # WebDriverAgent hâlâ kapanan uygulamayı önde sanıyor
    reads = phone.paths().count("/source?format=json")
    state = driver.get_screen()
    assert (state.is_target_app, state.foreground_app, state.tree_available) == (False, "", False)
    assert phone.paths().count("/source?format=json") == reads


def test_launch_waits_for_the_new_process(
    driver: IosDriver, phone: FakePhone, monkeypatch: pytest.MonkeyPatch
) -> None:
    old = phone.pid
    seen = [(APP, old), (SPRINGBOARD, 1), (APP, old + 1), (APP, old + 1)]
    monkeypatch.setattr(WdaClient, "active_app", lambda self: seen.pop(0))
    driver.launch()
    assert len(seen) == 1


def test_watched_value_in_the_log(driver: IosDriver) -> None:
    driver.watch_strings(("AGC-1",))
    log(driver).lines = [LogLine(0.0, 101, "agd", "giriş AGC-1"), LogLine(0.0, 101, "", "başka")]
    events = driver.drain_events()
    assert [(e.type, e.metadata["value"]) for e in events] == [(DeviceEventType.LOG_MATCH, "AGC-1")]
    assert [line.text for line in driver.drain_log_lines()] == ["agd(101): giriş AGC-1", "log(101): başka"]


# ------------------------------------------------------------------ aksiyonlar
def test_text_is_typed_and_read_back(driver: IosDriver, phone: FakePhone) -> None:
    phone.value = "Mer"
    result = act(driver, ActionType.INPUT_TEXT, "not", payload="Merhaba")
    assert result.ok, result
    assert result.text_after == "Mer"
    assert result.achieved["text_after_length"] == 3
    typed = dict(phone.requests)["/element/E1/value"]
    assert typed["value"] == list("Merhaba")
    taps = [body for path, body in phone.requests if path == "/wda/tap"]
    assert taps[-1] == {"x": 201, "y": 72}  # boş yere: klavye kapansın


def test_text_waits_until_the_focus_is_on_the_tapped_field(driver: IosDriver, phone: FakePhone) -> None:
    not_ = next(e for e in driver.get_screen().elements if e.locator.resource_id == "not").bounds
    size = {"width": not_.x2 - not_.x1, "height": not_.y2 - not_.y1}
    phone.boxes = {
        "ESKI": {"x": not_.x1, "y": not_.y2 + 40, **size},
        "YENI": {"x": not_.x1, "y": not_.y1, **size},
    }
    phone.focus = ["ESKI", "YENI"]
    assert act(driver, ActionType.INPUT_TEXT, "not", payload="Merhaba").ok
    typed = [path for path in phone.paths() if path.endswith("/value") and "attribute" not in path]
    assert typed == ["/element/YENI/value"]


def test_focus_elsewhere_is_accepted_after_the_wait(driver: IosDriver, phone: FakePhone) -> None:
    phone.boxes = {"E1": {"x": 0, "y": 700, "width": 10, "height": 10}}  # satıra dokunuldu, alan başka yerde
    assert act(driver, ActionType.INPUT_TEXT, "not", payload="Merhaba").ok
    assert phone.paths().count("/element/active") > 1


def test_text_is_never_typed_into_another_field(driver: IosDriver, phone: FakePhone) -> None:
    phone.source = screen(
        node("NavigationBar", (0, 62, 402, 54)),
        node("TextField", (20, 130, 340, 40), rawIdentifier="eposta"),
        node("SecureTextField", (20, 180, 340, 40), rawIdentifier="parola"),
    )
    phone.boxes = {"EPOSTA": {"x": 20, "y": 130, "width": 340, "height": 40}}
    phone.focus = ["EPOSTA"]  # klavye parolayı örtüyor: dokunuş alana ulaşmıyor
    assert act(driver, ActionType.INPUT_TEXT, "parola", payload="gizli").error_code == "ACTION_FAILED"
    assert not [path for path in phone.paths() if path.endswith(("/value", "/clear"))]
    phone.boxes["PAROLA"] = {"x": 20, "y": 180, "width": 340, "height": 40}
    phone.requests.clear()
    phone.focus = ["EPOSTA"] * 7 + ["PAROLA"]  # ikinci dokunuşta, klavye kapanınca
    assert act(driver, ActionType.INPUT_TEXT, "parola", payload="gizli").ok
    assert "/element/PAROLA/value" in phone.paths()
    assert "/element/EPOSTA/value" not in phone.paths()


def test_newline_that_closes_the_field_is_not_a_failure(driver: IosDriver, phone: FakePhone) -> None:
    phone.value = WdaError("stale element reference", "alan yok")
    result = act(driver, ActionType.INPUT_TEXT, "not", payload="bir\niki")
    assert result.ok, result
    assert result.text_after is None
    assert result.achieved["field_closed"]
    assert not act(driver, ActionType.INPUT_TEXT, "not", payload="tek satır").ok  # beklenmedik kapanma


def test_blank_tap_avoids_the_navigation_bar(driver: IosDriver, phone: FakePhone) -> None:
    bar, field = (0, 62, 402, 54), (20, 200, 340, 40)
    phone.source = screen(node("NavigationBar", bar), node("TextField", field, rawIdentifier="not"))
    assert act(driver, ActionType.INPUT_TEXT, "not", payload="Merhaba").ok
    last = [body for path, body in phone.requests if path == "/wda/tap"][-1]
    assert 116 < last["y"] < 194


def test_long_text_and_missing_target_are_refused(driver: IosDriver) -> None:
    assert act(driver, ActionType.INPUT_TEXT, "not", payload="a" * 5000).error_code == "TEXT_TOO_LONG"
    assert act(driver, ActionType.TAP).error_code == "ELEMENT_NOT_FOUND"
    assert act(driver, ActionType.SYSTEM, params={"command": "trim_memory"}).error_code == UNSUPPORTED


def test_back_uses_the_button_the_keyboard_then_the_edge(driver: IosDriver, phone: FakePhone) -> None:
    assert act(driver, ActionType.BACK).achieved["method"] == "edge_swipe"
    bar = node(
        "NavigationBar", (0, 62, 402, 54), node("Button", (16, 66, 44, 44), rawIdentifier="BackButton")
    )
    phone.source = screen(bar, node("Keyboard", (0, 583, 402, 233)))
    assert act(driver, ActionType.BACK).achieved["method"] == "return_key"
    assert act(driver, ActionType.BACK).achieved["method"] == "back_button"


def test_background_waits_until_the_app_has_left(driver: IosDriver, phone: FakePhone) -> None:
    phone.slow_home = 5
    assert act(driver, ActionType.BACKGROUND).ok
    assert phone.front == SPRINGBOARD
    phone.front, phone.slow_home = APP, 10_000  # hiç gelmezse sonsuza kadar beklenmez
    assert act(driver, ActionType.BACKGROUND).ok


def test_foreground_needs_a_running_app(driver: IosDriver, phone: FakePhone) -> None:
    assert act(driver, ActionType.FOREGROUND).ok
    phone.alive = set()
    assert not act(driver, ActionType.FOREGROUND).ok


def test_output_avoids_folders_the_simulator_cannot_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(module, "UNWRITABLE", (tmp_path.resolve().as_posix() + "/gecici/",))
    monkeypatch.setattr(module, "OUTPUT_FALLBACK", tmp_path / "ev")
    assert module.output_folder(tmp_path / "rapor", "K") == (tmp_path / "rapor" / "tmp" / "ios").resolve()
    assert module.output_folder(tmp_path / "gecici" / "rapor", "K") == tmp_path / "ev" / "K"


def test_fallback_output_is_deleted_at_the_end(
    driver: IosDriver, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert "app_output_missing" in [n["name"] for n in driver.drain_notices()]  # sahte simctl dosya açmaz
    monkeypatch.setattr(module, "OUTPUT_FALLBACK", tmp_path / "ev")
    driver._output = tmp_path / "ev" / "K1"
    driver._output.mkdir(parents=True)
    driver.teardown()
    assert not (tmp_path / "ev" / "K1").exists()
    assert (tmp_path / "ev").exists()


def test_profile_gives_the_size_in_points(tmp_path: Path) -> None:
    folder = tmp_path / "Contents" / "Resources"
    folder.mkdir(parents=True)
    profile = {"mainScreenWidth": 1206, "mainScreenHeight": 2622, "mainScreenScale": 3.0}
    (folder / "profile.plist").write_bytes(plistlib.dumps(profile))
    assert module.profile_size(str(tmp_path)) == (402, 874)
    assert module.profile_size("/yok") == (0, 0)


def test_only_macos_can_run(monkeypatch: pytest.MonkeyPatch, phone: FakePhone) -> None:
    monkeypatch.setattr(module, "is_macos", lambda: False)
    checks = module.environment_checks(Simctl(phone.run))
    assert [(c.name, c.ok) for c in checks] == [("macos", False)]
