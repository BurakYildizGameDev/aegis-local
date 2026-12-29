"""A8: Android stres komutları — sıra doğrulaması (`am kill` yalnızca arka planda), son görevlerden
geri yükleme, bellek baskısı, art arda BACK ve dokunuştan sonra döndürme."""

from __future__ import annotations

from typing import Any

from aegis.core.clock import FakeClock
from aegis.core.config import AndroidInputConfig
from aegis.core.models import TRIM_LEVEL_SPENT, ActionType
from aegis.drivers.android.input import AppTarget, InputPerformer

from .fakes import FakeAdb, FakeU2, done
from .test_input import PKG, action, element, screen

PROC_START = (
    "12-10 20:27:42.099   545   575 I am_proc_start: [0,{pid},10197,com.aegis.target,next-top-activity,"
    "{{com.aegis.target/com.aegis.target.MainActivity}}]\n"
)


class _World:
    """Ön plan + süreç durumu; adb ve u2 çağrılarını tek zaman çizgisinde kaydeder."""

    def __init__(self) -> None:
        self.foreground = PKG
        self.pids = "4397"
        self.starts: list[int] = []
        self.timeline: list[str] = []
        self.restore_on_click = True
        self.late_reads = 0  # yeni süreç satırı bu kadar okumadan sonra görünür
        self.buffer_lines: int | None = None  # events tamponu dolu: yalnızca son N satır okunur

    def shell(self, argv: list[str]) -> Any:
        if argv[0] == "pidof":
            return done(self.pids + "\n" if self.pids else "")
        if argv[:2] == ["am", "kill"]:
            self.timeline.append(f"am kill (fg={self.foreground})")
            self.pids = ""
            return done()
        if argv[0] == "logcat":
            starts = self.starts[-self.buffer_lines :] if self.buffer_lines else self.starts
            if self.starts and self.late_reads:
                self.late_reads -= 1
                starts = []
            return done("".join(PROC_START.format(pid=p) for p in starts))
        if argv[0] == "monkey":
            self.timeline.append("monkey")
            self.foreground = PKG
            return done()
        if argv[:2] == ["am", "send-trim-memory"]:
            self.timeline.append(" ".join(argv))
            return done()
        return None

    def press(self, key: str) -> None:
        self.timeline.append(f"press {key}")
        if key == "home":
            self.foreground = "com.google.android.apps.nexuslauncher"

    def click(self, x: int, y: int) -> None:
        self.timeline.append("click")
        if self.restore_on_click and not self.pids:
            self.starts.append(4573)
            self.pids = "4573"
            self.foreground = PKG


def make_world() -> tuple[InputPerformer, FakeU2, FakeAdb, _World, list[str]]:
    world = _World()
    device, adb = FakeU2(), FakeAdb()
    adb.shell_handler = world.shell
    device.on_click = world.click
    original_press = device.press

    def press(key: int | str) -> Any:
        world.press(str(key))
        return original_press(key)

    device.press = press  # type: ignore[method-assign]
    marked: list[str] = []

    def mark() -> None:
        marked.append(world.pids)
        world.timeline.append("mark_tool_kill")

    performer = InputPerformer(
        device,
        adb,
        FakeClock(),
        AndroidInputConfig(),
        AppTarget(PKG, ".LoginActivity"),
        (1080, 2400),
        current_app=lambda: (world.foreground, ".X"),
        on_tool_kill=mark,
    )
    return performer, device, adb, world, marked


def kill() -> Any:
    return action(ActionType.SYSTEM, command="kill_background")


def test_kill_refused_while_target_in_foreground() -> None:
    performer, _d, adb, world, marked = make_world()
    result = performer.perform(kill(), screen())
    assert (result.ok, result.error_code) == (False, "TARGET_IN_FOREGROUND")
    assert not any("am kill" in c[1] for c in adb.calls if c[0] == "shell")
    assert marked == []
    assert world.pids == "4397"


def test_process_death_sequence_home_mark_kill_recents() -> None:
    performer, _d, _adb, world, marked = make_world()
    state = screen()
    background = performer.perform(action(ActionType.BACKGROUND, duration_ms=1000), state)
    assert background.ok
    assert background.achieved == {"duration_ms": 1000}
    killed = performer.perform(kill(), state)
    assert killed.ok
    assert killed.achieved["killed"] is True
    assert killed.achieved["pids"] == [4397]
    assert marked == ["4397"]  # PID öldürmeden ÖNCE işaretlendi
    restored = performer.perform(action(ActionType.FOREGROUND, via="recents"), state)
    assert restored.ok
    assert restored.achieved["method"] == "recents"
    assert restored.achieved["process_started"] is True
    assert restored.achieved["component"].endswith(".MainActivity")
    assert world.timeline == [
        "press home",
        "mark_tool_kill",
        "am kill (fg=com.google.android.apps.nexuslauncher)",
        "press recent",
        "click",
    ]


def test_leak_evidence_is_collected_before_the_process_is_killed() -> None:
    performer, _d, _adb, world, _marked = make_world()
    asked: list[tuple[int, ...]] = []

    def look(pids: tuple[int, ...]) -> None:
        asked.append(pids)
        world.timeline.append("look")

    performer.before_kill = look
    assert performer.perform(kill(), screen()).error_code == "TARGET_IN_FOREGROUND"
    assert asked == []  # öldürülmeyecek süreç için uygulama durdurulmaz
    performer.perform(action(ActionType.BACKGROUND, duration_ms=1000), screen())
    assert performer.perform(kill(), screen()).achieved["killed"] is True
    assert asked == [(4397,)]
    assert world.timeline[1:3] == ["look", "mark_tool_kill"]


def test_recents_detects_new_process_when_event_buffer_is_full() -> None:
    """Uzun açık emülatörde events tamponu dolu: yeni am_proc_start satırı en eskisini iter, satır sayısı
    değişmez. Yeni süreç sayıyla değil PID ile tanınmalı."""
    performer, _d, _adb, world, _marked = make_world()
    world.starts = [1001, 1002, 1003]
    world.buffer_lines = 3
    state = screen()
    performer.perform(action(ActionType.BACKGROUND, duration_ms=1000), state)
    assert performer.perform(kill(), state).achieved["killed"] is True
    restored = performer.perform(action(ActionType.FOREGROUND, via="recents"), state)
    assert restored.achieved["process_started"] is True


def test_recents_sees_a_process_that_starts_between_the_two_reads() -> None:
    """API 30'da görüldü: süreç, günlük okunduktan sonra ve ön plan sorulmadan önce başladı."""
    for reads, component in ((1, True), (10**6, False)):  # satır geç gelir / hiç gelmez (tampon silindi)
        performer, _d, _adb, world, _marked = make_world()
        state = screen()
        performer.perform(action(ActionType.BACKGROUND, duration_ms=1000), state)
        assert performer.perform(kill(), state).achieved["killed"] is True
        world.late_reads = reads
        restored = performer.perform(action(ActionType.FOREGROUND, via="recents"), state)
        assert restored.achieved["process_started"] is True
        assert ("component" in restored.achieved) is component
        if component:
            assert restored.achieved["component"].endswith(".MainActivity")
            assert restored.achieved["start_reason"]


def test_recents_with_a_living_process_is_not_a_restart() -> None:
    performer, _d, _adb, world, _marked = make_world()
    state = screen()
    performer.perform(action(ActionType.BACKGROUND, duration_ms=1000), state)
    world.foreground = PKG  # süreç öldürülmedi, kart uygulamayı öne getirdi
    restored = performer.perform(action(ActionType.FOREGROUND, via="recents"), state)
    assert restored.achieved == {"method": "recents", "process_started": False}


def test_kill_when_not_running_and_recents_fallback() -> None:
    performer, _d, _adb, world, _m = make_world()
    world.foreground = "launcher"
    world.pids = ""
    result = performer.perform(kill(), screen())
    assert result.ok
    assert result.achieved["killed"] is False
    world.restore_on_click = False  # son görevlerde kart yok → yedek: monkey
    fallback = performer.perform(action(ActionType.FOREGROUND, via="recents"), screen())
    assert fallback.ok
    assert fallback.achieved == {"method": "launcher_fallback"}
    assert world.timeline[-2:] == ["press home", "monkey"]


def test_trim_memory_and_unknown_command() -> None:
    performer, _d, adb, world, _m = make_world()
    ok = performer.perform(action(ActionType.SYSTEM, command="trim_memory", level="running_low"), screen())
    assert ok.ok
    assert ok.achieved == {"level": "RUNNING_LOW", "spent_levels": ["RUNNING_MODERATE", "RUNNING_LOW"]}
    assert world.timeline[-1] == "am send-trim-memory com.aegis.target RUNNING_LOW"
    adb.shell_handler = lambda argv: done("Error: Unknown level") if argv[1] == "send-trim-memory" else None
    assert not performer.perform(action(ActionType.SYSTEM, command="trim_memory"), screen()).ok
    assert not performer.perform(action(ActionType.SYSTEM, command="reboot"), screen()).ok


def test_trim_level_the_process_already_had_is_a_refusal() -> None:
    """Ölçüldü (497 kayıt): 1109 bildirimin 268'i reddedildi; süreç ağırını almışken hafifi gönderiliyordu."""
    performer, _d, adb, _w, _m = make_world()
    trace = (
        "\nException occurred while executing 'send-trim-memory':\n"
        "java.lang.IllegalArgumentException: Unable to set a higher trim level than current level\n"
    )
    adb.shell_handler = lambda argv: done(trace, rc=255) if argv[1] == "send-trim-memory" else None
    result = performer.perform(
        action(ActionType.SYSTEM, command="trim_memory", level="RUNNING_LOW"), screen()
    )
    assert not result.ok
    assert result.error_code == TRIM_LEVEL_SPENT


def test_kill_without_foreground_reader_is_unsupported() -> None:
    performer, _d, _adb, _w, _m = make_world()
    performer.current_app = None
    result = performer.perform(kill(), screen())
    assert not result.ok
    assert "desteklenmiyor" in (result.error_detail or "")


def test_rapid_back_and_tap_then_rotate() -> None:
    performer, device, _adb, _w, _m = make_world()
    state = screen()
    backs = performer.perform(action(ActionType.BACK, count=3, interval_ms=10), state)
    assert backs.ok
    assert backs.achieved["count"] == 3
    assert len(backs.achieved["intervals_ms"]) == 2
    assert all(i >= 9 for i in backs.achieved["intervals_ms"])
    assert sum(1 for e in device.log if e == ("press", "back")) == 3
    target = element(state, "com.aegis.target:id/login_button").locator
    tapped = performer.perform(action(ActionType.TAP, target, rotate_after_ms=20), state)
    assert tapped.ok
    assert tapped.achieved["rotate_after_ms"] >= 20
    assert tapped.achieved["target_rotate_after_ms"] == 20
    assert tapped.achieved["orientation"] == "l"
    clicks = [i for i, e in enumerate(device.log) if e[0] == "click"]
    rotations = [i for i, e in enumerate(device.log) if e[0] == "orientation"]
    assert clicks
    assert rotations
    assert clicks[-1] < rotations[-1]  # önce dokunuş, sonra döndürme
