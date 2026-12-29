"""logcat.py ayrıştırıcıları ve birleştirici — gerçek API 34 yakalamaları (tests/fixtures/android/logcat)."""

from __future__ import annotations

import io
import threading
from collections.abc import Sequence
from typing import Any

import pytest

from aegis.core.models import DeviceEventType
from aegis.drivers.android.logcat import (
    BACKGROUND_START_REFUSED,
    STREAMS,
    EventAssembler,
    LogcatHub,
    PidTracker,
    belongs_to,
    component_in,
    parse_am_event,
    parse_anr_main,
    parse_crash_buffer,
    parse_events_buffer,
    parse_line,
)

from .fakes import FakeAdb, done, fixture

PKG = "com.aegis.target"


def lc(name: str) -> str:
    return fixture(f"logcat/{name}.txt")


def test_parse_line_epoch_format() -> None:
    line = parse_line("         1796848166.529  4125  4125 E AndroidRuntime: FATAL EXCEPTION: main")
    assert line is not None
    assert (line.ts, line.pid, line.tid, line.level, line.tag, line.msg) == (
        1796848166.529,
        4125,
        4125,
        "E",
        "AndroidRuntime",
        "FATAL EXCEPTION: main",
    )
    padded = parse_line("  1796848180.142   543  1902 I am_kill : [0,4315,com.aegis.target,900,stop x]")
    assert padded is not None
    assert padded.tag == "am_kill"
    frame = parse_line("  1.5  1  1 F DEBUG   :       #00 pc 0000  /lib/libc.so (abort+1)")
    assert frame is not None
    assert frame.msg.startswith("      #00")  # girinti korunur
    assert parse_line("--------- beginning of crash") is None
    assert parse_line("") is None


def test_java_crash() -> None:
    [event] = parse_crash_buffer(lc("java_crash"), PKG)
    assert event.type is DeviceEventType.CRASH_MANAGED
    assert event.pid == 4125
    assert event.summary == "java.lang.IllegalArgumentException: title too long: 5001"
    assert event.metadata["process"] == PKG
    assert event.metadata["thread"] == "main"
    assert event.metadata["root_exception"] == "java.lang.IllegalArgumentException"
    assert event.metadata["frames"] >= 10
    assert "\tat com.aegis.target.EditorFragment.onViewCreated$lambda$2(EditorFragment.kt:40)" in event.raw
    assert event.raw.startswith("FATAL EXCEPTION: main\nProcess: com.aegis.target, PID: 4125")


def test_java_crash_caused_by_root() -> None:
    [event] = parse_crash_buffer(lc("java_crash_caused_by"), PKG)
    assert event.metadata["exception"] == "java.lang.RuntimeException"
    assert event.metadata["root_exception"] == "java.lang.IllegalStateException"
    assert event.metadata["caused_by"] == 1


@pytest.mark.parametrize(
    ("raw", "refused"),
    [
        (
            "java.lang.RuntimeException: Unable to start receiver com.x.R\nCaused by: "
            "android.app.BackgroundServiceStartNotAllowedException: Not allowed to start service Intent {}",
            True,
        ),
        ("java.lang.IllegalStateException: Not allowed to start service Intent { cmp=a/.B }: app is", True),
        ("java.lang.IllegalStateException: experimental sync without token", False),
        ("java.lang.RuntimeException: log: Not allowed to start service Intent", False),
        ("", False),
    ],
)
def test_background_start_refused_pattern(raw: str, refused: bool) -> None:
    assert bool(BACKGROUND_START_REFUSED.search(raw)) is refused


def test_java_crash_marks_background_start_refusal() -> None:
    raw = (
        "--------- beginning of crash\n"
        "1.0  1  1 E AndroidRuntime: FATAL EXCEPTION: main\n"
        "1.0  1  1 E AndroidRuntime: Process: com.aegis.target, PID: 4125\n"
        "1.0  1  1 E AndroidRuntime: java.lang.IllegalStateException: Not allowed to start service Intent {}"
    )
    [event] = parse_crash_buffer(raw, PKG)
    assert event.metadata["background_start_refused"] is True


def test_interleaved_two_pids() -> None:
    events = parse_crash_buffer(lc("interleaved_two_pids"), PKG)
    assert [(e.pid, e.metadata["exception"]) for e in events] == [
        (4125, "java.lang.IllegalArgumentException"),
        (4315, "java.lang.IllegalStateException"),
    ]
    assert all("4315" not in e.raw for e in events[:1])  # satırlar PID'lere doğru dağıldı


def test_native_abort_and_segv() -> None:
    [abort] = parse_crash_buffer(lc("native_abort"), PKG)
    assert abort.type is DeviceEventType.CRASH_NATIVE
    assert (abort.pid, abort.metadata["signal"], abort.summary) == (4441, "SIGABRT", "SIGABRT")
    assert "Java_com_aegis_target_NativeLib_check" in abort.raw
    assert abort.raw.startswith("*** *** ***")
    [segv] = parse_crash_buffer(lc("native_segv"), PKG)
    assert segv.metadata["signal"] == "SIGSEGV"


def test_abort_message_in_summary() -> None:
    text = "\n".join(
        f"  10.0{i}  900  900 F DEBUG   : {msg}"
        for i, msg in enumerate(
            [
                "*** *** *** *** *** *** *** *** *** *** *** *** *** *** *** ***",
                "pid: 77, tid: 77, name: aegis.target  >>> com.aegis.target <<<",
                "signal 6 (SIGABRT), code -1 (SI_QUEUE), fault addr --------",
                "Abort message: 'boom: aborting'",
            ]
        )
    )
    [event] = parse_crash_buffer(text, PKG)
    assert event.summary == "SIGABRT: boom: aborting"
    assert event.metadata["abort_message"] == "boom: aborting"


def test_other_packages_filtered() -> None:
    """Boot sırasında çöken systemui gibi başka süreçler olay üretmez."""
    other = lc("java_crash").replace("Process: com.aegis.target", "Process: com.android.systemui")
    assert parse_crash_buffer(other, PKG) == []
    assert parse_crash_buffer(lc("native_abort").replace(">>> com.aegis.target <<<", ">>> x <<<"), PKG) == []
    assert parse_anr_main(lc("anr_input"), "com.other") == []
    assert belongs_to("com.aegis.target:remote", PKG)
    assert not belongs_to("com.aegis.targetx", PKG)


def test_anr_main_blocks() -> None:
    [anr] = parse_anr_main(lc("anr_input"), PKG)
    assert anr.type is DeviceEventType.ANR
    assert anr.pid == 4586
    assert anr.metadata["category"] == "input"
    assert anr.metadata["activity"] == "com.aegis.target/.HeavyActivity"
    assert anr.metadata["reason"].startswith("Input dispatching timed out")
    assert anr.summary == "ANR in com.aegis.target (com.aegis.target/.HeavyActivity)"
    [broadcast] = parse_anr_main(lc("anr_broadcast"), PKG)
    assert broadcast.metadata["category"] == "broadcast"
    assert broadcast.metadata["activity"] == ""


def test_events_buffer() -> None:
    events = parse_events_buffer(lc("am_events"))
    assert [e.tag for e in events][:4] == ["am_proc_start", "am_crash", "am_proc_died", "am_proc_start"]
    crash = events[1]
    assert (crash.pid, crash.process) == (4125, PKG)
    assert crash.fields == {
        "exception": "java.lang.IllegalArgumentException",
        "message": "title too long: 5001",
        "file": "EditorFragment.kt",
        "line": "40",
    }
    native = next(e for e in events if e.tag == "am_crash" and e.fields["exception"] == "Native crash")
    assert native.pid == 543  # native am_crash'te pid system_server'dır
    anr = next(e for e in events if e.tag == "am_anr")
    assert anr.fields["reason"].startswith("Input dispatching timed out (c02bb1e")
    kill = next(e for e in events if e.tag == "am_kill")
    assert kill.fields["reason"].startswith("stop com.aegis.target due to")
    start = events[0]
    assert start.fields["component"] == "{com.aegis.target/com.aegis.target.LoginActivity}"


def test_am_message_with_commas_and_malformed() -> None:
    line = parse_line("  1.0  1  2 I am_crash: [10,0,com.aegis.target,1,java.lang.X,a, b, c,F.kt,3,0]")
    assert line is not None
    event = parse_am_event(line)
    assert event is not None
    assert event.fields["message"] == "a, b, c"
    for bad in ("am_crash: [1,2]", "am_anr: [x,y,z,w,r]", "am_crash: not a list", "am_unknown: [1]"):
        parsed = parse_line(f"  1.0  1  2 I {bad}")
        assert parsed is not None
        assert parse_am_event(parsed) is None


def _all_streams(raw: dict[str, str]) -> list[tuple[float, str, str]]:
    lines: list[tuple[float, str, str]] = []
    for stream, text in raw.items():
        for row in text.splitlines():
            if (parsed := parse_line(row)) is not None:
                lines.append((parsed.ts, stream, row))
    return sorted(lines)


def test_assembler_dedupes_across_streams_and_ignores_tool_kills() -> None:
    """Gerçek oturum: T01, T03, T04, T02 + araç force-stop'ları + kill -9 → her hata tek olay."""
    raw = {
        "crash": lc("interleaved_two_pids") + "\n" + lc("native_abort"),
        "events": lc("am_events"),
        "main": lc("anr_input"),
    }
    assembler = EventAssembler(PKG)
    assembler.pids.mark_tool_kill((4514, 4586, 4665))  # betiğin kendi force-stop'ları
    out = []
    for ts, stream, row in _all_streams(raw):
        assembler.feed(stream, row)
        out += assembler.poll(ts)
    out += assembler.poll(assembler.latest + 10, force=True)
    summary = [(e.type, e.pid, tuple(e.metadata.get("confirmed_by", ()))) for e in out]
    assert summary == [
        (DeviceEventType.CRASH_MANAGED, 4125, ("am_crash",)),
        (DeviceEventType.CRASH_MANAGED, 4315, ("am_crash",)),
        (DeviceEventType.CRASH_NATIVE, 4441, ("am_crash",)),
        (DeviceEventType.ANR, 4586, ("am_anr",)),
        (DeviceEventType.PROCESS_DIED, 4727, ()),
    ]
    assert not assembler.pending()


def test_am_crash_alone_when_crash_buffer_missed() -> None:
    assembler = EventAssembler(PKG, to_host=lambda ts: ts - 1000)
    assembler.feed_many(
        "events", [r for r in lc("am_events").splitlines() if "am_crash" in r or "am_anr" in r]
    )
    assert assembler.poll(1796848167.0) == []  # bekletiliyor
    events = assembler.poll(1796848300.0)
    assert [e.type for e in events] == [
        DeviceEventType.CRASH_MANAGED,
        DeviceEventType.CRASH_MANAGED,
        DeviceEventType.CRASH_NATIVE,
        DeviceEventType.ANR,
    ]
    assert events[0].timestamp == 1796848166.531 - 1000
    assert events[0].summary == "java.lang.IllegalArgumentException: title too long: 5001"
    assert events[2].pid is None


def _am_anr(ts: float) -> str:
    return f"  {ts:.3f}  543  600 I am_anr  : [0,4586,{PKG},1,Input dispatching timed out]"


def _anr_block(ts: float) -> list[str]:
    rows = (f"ANR in {PKG} ({PKG}/.HeavyActivity)", "PID: 4586", "Reason: Input dispatching timed out")
    return [f"  {ts:.3f}  543  700 E ActivityManager: {row}" for row in rows]


def test_anr_without_its_detailed_block_still_names_the_screen() -> None:
    """Cihaz testi 51681243886: ayrıntılı blok 10 sn'den geç geldi, ekran adı boş kaldı."""
    reason = f"Input dispatching timed out (5cbf56c {PKG}/{PKG}.HeavyActivity (server) is not responding)"
    assembler = EventAssembler(PKG)
    assembler.feed("events", _am_anr(100.0).replace("Input dispatching timed out", reason))
    [event] = assembler.poll(200.0)
    assert event.metadata["activity"] == f"{PKG}/.HeavyActivity"
    assert component_in("executing service com.x/com.y.Sync") == "com.x/com.y.Sync"
    assert component_in("Input dispatching timed out") == ""


def test_late_anr_block_belongs_to_the_freeze_already_reported() -> None:
    assembler = EventAssembler(PKG)
    assembler.feed("events", _am_anr(100.0))
    assert [e.type for e in assembler.poll(103.0)] == [DeviceEventType.ANR]
    assembler.feed_many("main", _anr_block(118.0))
    assert assembler.poll(120.0) == []
    # Aynı süreçte sonraki donma, kendi am_anr satırıyla: yeni olay.
    assembler.feed("events", _am_anr(135.0))
    assembler.feed_many("main", _anr_block(136.0))
    assert [e.metadata["confirmed_by"] for e in assembler.poll(140.0)] == [["am_anr"]]


def test_second_freeze_is_kept_when_the_first_block_never_came() -> None:
    assembler = EventAssembler(PKG)
    assembler.feed("events", _am_anr(100.0))
    assert len(assembler.poll(103.0)) == 1
    assembler.feed("events", _am_anr(130.0))
    assembler.feed_many("main", _anr_block(131.0))
    assert [e.metadata["confirmed_by"] for e in assembler.poll(135.0)] == [["am_anr"]]


def test_crash_block_after_am_crash_still_single() -> None:
    """am_crash erken gelir, crash bloğu bekleme süresi içinde: tek olay, doğrulamalı."""
    assembler = EventAssembler(PKG)
    crash_line = next(r for r in lc("am_events").splitlines() if "am_crash: [4125" in r)
    assembler.feed("events", crash_line)
    assembler.feed_many("crash", lc("java_crash").splitlines())
    [event] = assembler.poll(1796848170.0)
    assert event.metadata["confirmed_by"] == ["am_crash"]
    # Blok bekleme süresi dolduktan sonra ikinci kez gelirse (akış tekrarı) düşer.
    assembler.feed_many("crash", lc("java_crash").splitlines())
    assert assembler.poll(1796848175.0) == []


def test_header_only_crash_block_takes_exception_from_am_crash() -> None:
    """A17 geniş tur: kendi hata işleyicisi olan uygulamada crash buffer'da yalnızca başlık kaldı."""
    header = [
        "         1796848166.529  4125  4125 E AndroidRuntime: FATAL EXCEPTION: main",
        "         1796848166.529  4125  4125 E AndroidRuntime: Process: com.aegis.target, PID: 4125",
    ]
    crash_line = next(r for r in lc("am_events").splitlines() if "am_crash: [4125" in r)
    for am_first in (True, False):
        assembler = EventAssembler(PKG)
        if am_first:
            assembler.feed("events", crash_line)
        assembler.feed_many("crash", header)
        if not am_first:
            assembler.feed("events", crash_line)
        [event] = assembler.poll(1796848170.0) + assembler.poll(1796848300.0, force=True)
        assert event.metadata["exception"] == "java.lang.IllegalArgumentException"
        assert event.metadata["root_exception"] == "java.lang.IllegalArgumentException"
        assert event.summary == "java.lang.IllegalArgumentException: title too long: 5001"
        assert event.raw.endswith("java.lang.IllegalArgumentException: title too long: 5001")
        assert "am_line" not in event.metadata


def test_libc_fallback_without_tombstone() -> None:
    assembler = EventAssembler(PKG)
    assembler.pids.started(4441)
    libc = next(r for r in lc("native_abort").splitlines() if "Fatal signal" in r)
    assembler.feed("crash", libc)
    assert assembler.poll(1796848190.0) == []
    [event] = assembler.poll(1796848200.0)
    assert (event.type, event.pid, event.metadata["source"], event.summary) == (
        DeviceEventType.CRASH_NATIVE,
        4441,
        "libc",
        "SIGABRT",
    )
    unknown = EventAssembler(PKG)  # PID bilinmiyorsa (kısaltılmış süreç adı) güvenilmez
    unknown.feed("crash", libc)
    assert unknown.poll(1796848200.0, force=True) == []
    full = EventAssembler(PKG)  # tombstone gelince libc satırı ayrıca olay olmaz
    full.pids.started(4441)
    full.feed_many("crash", lc("native_abort").splitlines())
    assert [e.metadata["source"] for e in full.poll(1796848300.0)] == ["tombstone"]


def test_deaths_pidof_lmk_and_dedupe() -> None:
    assembler = EventAssembler(PKG)
    assembler.note_pidof([100], 10.0)
    assembler.note_pidof([100], 11.0)
    assembler.note_pidof([], 12.0)  # 100 kayboldu
    assembler.feed("events", "  12.5  543  600 I am_proc_died: [0,100,com.aegis.target,900,19]")
    [death] = assembler.poll(20.0)
    assert (death.type, death.pid, death.metadata["source"]) == (DeviceEventType.PROCESS_DIED, 100, "pidof")
    assembler.feed("events", "  30.0  543  600 I am_kill : [0,200,com.aegis.target,900,lmk]")
    [oom] = assembler.poll(40.0)
    assert oom.type is DeviceEventType.OOM_KILL
    assert oom.metadata["reason"] == "lmk"
    assembler.feed("events", "  50.0  543  600 I am_proc_died: [0,300,com.other.app,0,2]")
    assert assembler.poll(60.0) == []
    # A17 körlemesine tur: sistemin boş süreci budaması olağan; aynı PID'nin am_proc_died'ı da düşer.
    assembler.feed("events", "  70.0  543  600 I am_kill : [0,400,com.aegis.target,985,too many empty]")
    assembler.feed("events", "  70.1  543  600 I am_proc_died: [0,400,com.aegis.target,985,0]")
    assembler.feed("events", "  71.0  543  600 I am_kill : [0,401,com.aegis.target,985,empty #17]")
    assert assembler.poll(90.0) == []


@pytest.mark.parametrize(
    ("helper_announced", "main_survives", "dead"),
    [(False, True, []), (True, True, [17772]), (False, False, [17242, 17772])],
)
def test_short_lived_helper_process_is_not_a_death(
    helper_announced: bool, main_survives: bool, dead: list[int]
) -> None:
    """Asıl süreç yaşarken kapanan, sistemin başlatmadığı yan süreç ölüm değildir (tur 52019574849)."""
    assembler = EventAssembler(PKG)
    start = "543   573 I am_proc_start: [0,{},10192,com.aegis.target,top-activity,{{x}}]"
    assembler.feed("events", "  1.0  " + start.format(17242))
    assembler.note_pidof([17242], 2.0)
    assembler.note_pidof([17242, 17772], 3.0)
    if helper_announced:  # ör. ikinci gerçek süreç: satırı pidof'tan sonra gelebilir
        assembler.feed("events", "  3.1  " + start.format(17772))
    assembler.note_pidof([17242] if main_survives else [], 4.0)
    assert sorted(e.pid or 0 for e in assembler.poll(20.0)) == dead


def test_watch_marks_own_and_foreign_processes() -> None:
    """A7: hedef dışı süreçteki eşleşme de olay olur (`own=False` → PRIV-LOG-003)."""
    assembler = EventAssembler(PKG)
    assembler.watch(("AGC-7f3a", "", "Agc!x"))
    assembler.feed(
        "events", "  1.0  543  573 I am_proc_start: [0,4125,10192,com.aegis.target,top-activity,{x}]"
    )
    assembler.feed("main", "  2.0  4125  4130 D OkHttp: Authorization: AGC-7f3a Agc!x")
    assembler.feed("main", "  2.1  999  999 D other: AGC-7f3a")
    assembler.feed("main", "  2.2  4125  4130 D Login: nothing here")
    assembler.feed("main", "  2.3  6611  6640 D UiObject2: Setting text to 'AGC-7f3a'.")  # aracın kendi logu
    dumper = "AccessibilityNodeInfoDumper: Skipping invisible child: text: AGC-7f3a"
    assembler.feed("main", f"  2.4  6611  6640 I {dumper}")
    assembler.feed("main", "  2.5  6611  6640 I uidumper: detect toast:[AGC-7f3a saved, Target]")
    assembler.feed("main", "  2.6  6611  6640 W ByMatcher: Node returned null child: text: AGC-7f3a")
    clip = "AutoPasteSuggestionHelper: Clip items are [ClipItem{ text=AGC-7f3a }]"  # aracın yapıştırdığı
    assembler.feed("main", f"  2.7  2210  2240 W {clip}")
    own_a, own_b, foreign = assembler.poll(3.0)
    assert own_a.type is DeviceEventType.LOG_MATCH
    assert (own_a.pid, own_a.metadata["value"], own_a.metadata["tag"]) == (4125, "AGC-7f3a", "OkHttp")
    assert own_a.metadata["own"] is True
    assert own_b.metadata["value"] == "Agc!x"
    assert (foreign.pid, foreign.metadata["own"]) == (999, False)


def test_main_filter_uses_watch_automaton() -> None:
    from aegis.core.textsearch import AhoCorasick
    from aegis.drivers.android.logcat import _main_filter

    watch = AhoCorasick(["AGC-1"])
    assert _main_filter("D x: AGC-1", watch)
    assert _main_filter("E AndroidRuntime: FATAL", watch)
    assert not _main_filter("D x: hello", watch)


def test_pid_tracker() -> None:
    tracker = PidTracker()
    assert tracker.observe([]) == []
    assert tracker.observe([5]) == []
    assert tracker.current == 5
    assert tracker.observe([6]) == [5]  # yeniden başladı
    assert tracker.observe([]) == [6]
    assert tracker.current is None
    tracker.mark_tool_kill([])
    tracker.mark_tool_kill([6])
    assert tracker.tool_killed == {6}
    assert tracker.known == {5, 6}


def test_pid_tracker_unreaped_old_process_is_not_a_death() -> None:
    """API 30: çökme + otomatik yeniden başlatma; `pidof` eski ve yeni PID'i değişen sırayla döndürür."""
    tracker = PidTracker()
    tracker.observe([20992])
    tracker.started(21096)  # am_proc_start (yeni süreç)
    assert tracker.observe([21096, 20992]) == []
    assert tracker.current == 21096  # en son başlayan
    assert tracker.observe([20992, 21096]) == []  # sıra değişti: ölüm yok
    assert tracker.current == 21096
    assert tracker.observe([21096]) == [20992]  # yalnızca gerçekten kaybolan
    assert tracker.primary([7, 9]) == 9  # hiç bilinmiyorsa en büyüğü
    assert tracker.primary([]) is None


def test_tool_killed_deaths_dropped_immediately() -> None:
    assembler = EventAssembler(PKG)
    assembler.note_pidof([300], 1.0)
    assembler.pids.mark_tool_kill([300])
    assembler.feed(
        "events", "  2.0  543  600 I am_kill : [0,300,com.aegis.target,0,stop com.aegis.target due to x]"
    )
    assembler.note_pidof([], 2.5)
    assert not assembler.pending()
    assert assembler.poll(10.0) == []


def test_raw_capped() -> None:
    long = "x" * 70_000
    text = (
        "  1.0  9  9 E AndroidRuntime: FATAL EXCEPTION: main\n"
        "  1.0  9  9 E AndroidRuntime: Process: com.aegis.target, PID: 9\n"
        f"  1.0  9  9 E AndroidRuntime: java.lang.IllegalStateException: {long}\n"
    )
    [event] = parse_crash_buffer(text, PKG)
    assert len(event.raw) < 66_000
    assert "karakter kesildi" in event.raw


# ---------------------------------------------------------------- LogcatHub
class FakeProc:
    def __init__(self, lines: list[str]) -> None:
        self.stdout = io.BytesIO("".join(f"{line}\r\n" for line in lines).encode())
        self.terminated = False

    def terminate(self) -> None:
        self.terminated = True

    def wait(self, timeout: float | None = None) -> int:
        return 0


def test_hub_restarts_with_backoff_and_since_time() -> None:
    adb = FakeAdb()
    opened: list[list[str]] = []
    sleeps: list[float] = []
    stop_after = threading.Event()
    first = [
        "  1796848166.529  4125  4125 E AndroidRuntime: FATAL EXCEPTION: main",
        "  1796848166.529  4125  4125 E AndroidRuntime: Process: com.aegis.target, PID: 4125",
    ]
    batches = [first, [], [], [first[1], "  1796848167.000  4125  4125 E AndroidRuntime: tail"]]

    def opener(argv: Sequence[str]) -> Any:
        opened.append(list(argv))
        if len(opened) > len(batches):
            stop_after.set()
            hub._stop.set()  # okuyucu thread'in içinden: yalnızca bayrak
            return FakeProc([])
        return FakeProc(batches[len(opened) - 1])

    hub = LogcatHub(adb, opener=opener, sleep=sleeps.append, streams={"crash": STREAMS["crash"]})
    hub.start(clear=True)
    assert stop_after.wait(5)
    hub.stop()
    assert ("logcat", "-b", "all", "-c") in adb.calls
    assert ("logcat", "-G", "16M") not in adb.calls  # boyutlar okunamadı: dokunulmaz
    assert opened[0] == list(STREAMS["crash"])
    assert opened[1][:3] == ["logcat", "-T", "1796848166.529"]
    assert sleeps[:4] == [0.5, 1.0, 2.0, 0.5]  # boş akışta ikiye katlanır, satır gelince sıfırlanır
    lines = [line for _, line in hub.drain_lines()]
    assert lines == [*first, "  1796848167.000  4125  4125 E AndroidRuntime: tail"]  # tekrar eden atlandı
    notices = hub.drain_notices()
    assert {n["name"] for n in notices} == {"log_stream_restarted"}
    assert notices[0]["stream"] == "crash"


def test_hub_context_includes_crash_buffer_but_not_events() -> None:
    lines = {
        "crash": ["  2.0  3812  3812 E AndroidRuntime: java.lang.IllegalArgumentException: title too long"],
        "events": ["  2.1  543  600 I am_crash: [0,3812,com.aegis.target]"],
    }
    opens: dict[str, int] = {"crash": 0, "events": 0}
    both_reopened = threading.Event()
    lock = threading.Lock()

    def opener(argv: Sequence[str]) -> Any:
        name = "crash" if "crash" in argv else "events"
        with lock:
            opens[name] += 1
            first = opens[name] == 1
            if all(n >= 2 for n in opens.values()):
                both_reopened.set()  # iki akış da satırlarını bitirip yeniden açıldı
        return FakeProc(lines[name] if first else [])

    hub = LogcatHub(
        FakeAdb(), opener=opener, sleep=lambda s: None, streams={k: STREAMS[k] for k in ("crash", "events")}
    )
    hub.start(clear=False)
    assert both_reopened.wait(5)
    hub.stop()
    assert [line.split(": ", 1)[1] for line in hub.drain_context()] == [
        "java.lang.IllegalArgumentException: title too long"
    ]


def test_hub_main_filter_and_open_error() -> None:
    adb = FakeAdb()
    calls = 0
    done = threading.Event()

    def opener(argv: Sequence[str]) -> Any:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise OSError("adb yok")
        if calls == 2:
            return FakeProc(
                [
                    "  1.0  543  600 E ActivityManager: ANR in com.aegis.target",
                    "  1.1  100  100 D Chatty: gürültü",
                    "  1.2  100  100 D App: token=AGC-1",
                ]
            )
        done.set()
        hub._stop.set()
        return FakeProc([])

    hub = LogcatHub(adb, opener=opener, sleep=lambda s: None, streams={"main": STREAMS["main"]})
    hub.watch = ("AGC-1",)
    hub.start(clear=False)
    assert done.wait(5)
    hub.stop()
    assert adb.calls == []
    assert [line.split()[-1] for _, line in hub.drain_lines()] == ["com.aegis.target", "token=AGC-1"]
    assert [line.split()[-1] for line in hub.drain_context()] == [
        "com.aegis.target",
        "gürültü",
        "token=AGC-1",
    ]
    assert hub.drain_context() == []  # (A9) kanıt tamponu süzgeçsiz ve bir kez verilir
    assert any("error" in n for n in hub.drain_notices())


def test_events_buffer_api30_am_crash_without_recoverable() -> None:
    """API 30 (gerçek yakalama): `am_crash` 8 alanlı; başka paketlerin süreçleri süzülür."""
    events = parse_events_buffer(lc("am_events_api30"))
    crashes = [e for e in events if e.tag == "am_crash"]
    assert [(e.pid, e.fields["exception"], e.fields["file"], e.fields["line"]) for e in crashes] == [
        (3327, "java.lang.IllegalArgumentException", "EditorFragment.kt", "40"),
        (5478, "java.lang.IllegalStateException", "Fragment.java", crashes[1].fields["line"]),
        (502, "Native crash", "unknown", "0"),
    ]
    assembler = EventAssembler(PKG)
    assembler.feed_many("events", lc("am_events_api30").splitlines())
    out = assembler.poll(assembler.latest + 10, force=True)
    managed = [e for e in out if e.type is DeviceEventType.CRASH_MANAGED]
    assert [e.pid for e in managed] == [3327, 5478]  # crash buffer olmadan am_crash tek başına
    assert all(e.metadata["process"] == PKG for e in out)


def test_hub_grows_small_buffers_and_restores_on_stop() -> None:
    adb = FakeAdb()
    sizes = (
        "main: ring buffer is 256 KiB (224 KiB consumed), max entry is 5120 B, max payload is 4068 B\n"
        "system: ring buffer is 16 MiB (6 KiB consumed), max entry is 5120 B\n"
        "crash: ring buffer is 1 MiB (0 B consumed)\n"
    )
    adb.responses[("logcat", "-g")] = [done(sizes)]
    hub = LogcatHub(adb, opener=lambda argv: FakeProc([]), sleep=lambda s: None, streams={})
    hub.start(clear=True)
    assert ("logcat", "-G", "16M") in adb.calls
    hub.stop()
    assert ("logcat", "-b", "crash", "-G", "1024K") in adb.calls
    assert ("logcat", "-b", "main", "-G", "256K") in adb.calls
    assert not any(c[:3] == ("logcat", "-b", "system") and "-G" in c for c in adb.calls)  # zaten büyüktü
    big = FakeAdb()
    big.responses[("logcat", "-g")] = [done("main: ring buffer is 16 MiB (1 KiB consumed)\n")]
    LogcatHub(big, opener=lambda argv: FakeProc([]), streams={}).start(clear=True)
    assert ("logcat", "-G", "16M") not in big.calls


def test_external_web_address_opened_by_target_only() -> None:
    """Yalnızca hedef uygulamanın (uid) başka pakette açtığı web adresi olay olur (ADR 0027)."""
    lines = lc("activity_start_api34").splitlines()
    assembler = EventAssembler(PKG)
    assembler.feed_many("main", lines)
    assert assembler.poll(assembler.latest, force=True) == []  # uid bilinmiyorsa tahmin edilmez
    assembler.uid = 10207
    assembler.feed_many("main", lines)
    (event,) = assembler.poll(assembler.latest, force=True)
    assert event.type is DeviceEventType.LEFT_TARGET_APP
    assert event.metadata["host"] == "aegis-redirect.invalid"
    assert event.metadata["foreground_app"] == "com.android.chrome"
    assert event.timestamp == 1797096029.206
    api30 = (
        "1797096029.206 542 603 I ActivityTaskManager: START u0 {act=android.intent.action.VIEW "
        "dat=http://Evil.Example:8080/... cmp=com.android.chrome/.X} from uid 10207"
    )
    assembler.feed("main", api30)
    (event,) = assembler.poll(assembler.latest, force=True)
    assert (event.metadata["scheme"], event.metadata["host"]) == ("http", "evil.example")


def test_death_explained_by_emitted_crash_is_not_held() -> None:
    """Çökmesi yayımlanmış sürecin ölüm kaydı bekletilmez: yoksa her çökmede ~2,5 sn boşa beklenir."""
    crash = lc("java_crash").splitlines()
    last = max(line.ts for line in map(parse_line, crash) if line is not None)
    assembler = EventAssembler(PKG)
    assembler.feed_many("crash", crash)
    rows = lc("am_events").splitlines()
    assembler.feed("events", next(r for r in rows if "am_crash: [4125" in r))
    assembler.feed("events", f"{last:.3f}   500   500 I am_proc_died: [0,4125,{PKG},0,10]")
    assert assembler.pending()
    (event,) = assembler.poll(last + 0.6)
    assert event.type is DeviceEventType.CRASH_MANAGED
    assert not assembler.pending()
    assert assembler.poll(last + 10, force=True) == []  # ayrı bir "süreç öldü" olayı da üretmez


def test_force_stop_of_a_newborn_process_is_a_tool_kill() -> None:
    """Süreç `pidof`'a görünmeden kapatıldıysa da ölümü aracındır: bekletilmez, bulguya dönüşmez."""
    assembler = EventAssembler(PKG)
    reason = f"stop {PKG} due to from pid 4944"
    assembler.feed(
        "events", f"100.000   553   583 I am_proc_start: [0,4926,10211,{PKG},service,{{{PKG}/.S}}]"
    )
    assembler.feed("events", f"100.117   553  2122 I am_kill : [0,4926,{PKG},0,{reason}]")
    assembler.feed("events", f"100.120   553  2122 I am_proc_died: [0,4926,{PKG},0,10]")
    assembler.note_pidof([], 100.2)
    assert not assembler.pending()
    assert assembler.poll(200.0, force=True) == []
    # Sistemin öldürmesi (ör. aşırı CPU) olay olmaya devam eder; boş süreç budaması ("empty #17") olmaz.
    assembler.feed(
        "events", f"300.000   553  2122 I am_kill : [0,5000,{PKG},900,excessive cpu 9000 during 300000]"
    )
    (event,) = assembler.poll(310.0, force=True)
    assert event.pid == 5000


def test_app_that_kills_itself_has_quit() -> None:
    """Godot oyunu geri tuşunda kendi sürecini sonlandırır (motor turu 51663866769)."""
    assembler = EventAssembler(PKG)
    assembler.feed("events", f"10.000   553   583 I am_proc_start: [0,6614,10192,{PKG},top-activity,{{}}]")
    assembler.feed("main", "15.000  6614  6614 I Process : Sending signal. PID: 6614 SIG: 9")
    assembler.feed("events", f"15.050   553  2122 I am_proc_died: [0,6614,{PKG},0,2]")
    assert assembler.poll(30.0) == []


@pytest.mark.parametrize("start_first", [True, False])
def test_restart_library_kills_the_main_process_on_purpose(start_first: bool) -> None:
    """ProcessPhoenix ana süreci `:phoenix` sürecinden kapatır (kör tur 51891151545): çökme değildir."""
    assembler = EventAssembler(PKG)
    assembler.feed("events", f"10.000   553   583 I am_proc_start: [0,7223,10192,{PKG},top-activity,{{}}]")
    helper = f"14.900   553   583 I am_proc_start: [0,8325,10192,{PKG}:phoenix,activity,{{}}]"
    if start_first:
        assembler.feed("events", helper)
    assembler.feed("main", "15.000  8325  8325 I Process : Sending signal. PID: 7223 SIG: 9")
    if not start_first:  # akışlar ayrı okunur
        assembler.feed("events", helper)
    assembler.feed("events", f"15.050   553  2122 I am_proc_died: [0,7223,{PKG},0,2]")
    assert assembler.poll(30.0) == []


@pytest.mark.parametrize(
    "satir",
    [
        "15.000  7000  7000 I Process : Sending signal. PID: 6614 SIG: 9",  # başka süreç öldürdü
        "15.000  6614  6614 I Process : Sending signal. PID: 6614 SIG: 3",  # yalnız yığın dökümü ister
        "15.000  6614  6614 I MyTag   : Sending signal. PID: 6614 SIG: 9",
    ],
)
def test_other_signals_do_not_hide_a_death(satir: str) -> None:
    assembler = EventAssembler(PKG)
    assembler.feed("events", f"10.000   553   583 I am_proc_start: [0,6614,10192,{PKG},top-activity,{{}}]")
    assembler.feed("main", satir)
    assembler.feed("events", f"15.050   553  2122 I am_proc_died: [0,6614,{PKG},0,2]")
    assert [e.pid for e in assembler.poll(30.0)] == [6614]


@pytest.mark.parametrize(("bildirildi", "olumler"), [(False, []), (True, [6689])])
def test_crash_dump_copy_is_not_a_process_death(bildirildi: bool, olumler: list[int]) -> None:
    """Yerel çökmenin dökümü alınırken açılan kopya `pidof`'ta görünür (Li-Ri, aynı tur)."""
    assembler = EventAssembler(PKG)
    assembler.feed("events", f"10.000   553   583 I am_proc_start: [0,6595,10192,{PKG},top-activity,{{}}]")
    assembler.feed(
        "main",
        f"18.000  6595  6625 F libc    : Fatal signal 8 (SIGFPE), code 1 (FPE_INTDIV) in tid 6625 "
        f"(SDLThread), pid 6595 ({PKG[-15:]})",
    )
    if bildirildi:
        assembler.feed(
            "events", f"18.500   553   583 I am_proc_start: [0,6689,10192,{PKG},top-activity,{{}}]"
        )
    assembler.note_pidof([6595, 6689], 19.0)
    assembler.note_pidof([], 21.0)
    olaylar = assembler.poll(40.0, force=True)
    assert [e.pid for e in olaylar if e.type is DeviceEventType.CRASH_NATIVE] == [6595]
    assert [e.pid for e in olaylar if e.type is DeviceEventType.PROCESS_DIED] == olumler


def test_self_kill_survives_the_stream_filter() -> None:
    """Okuyucunun `main` süzgeci satırı atarsa kapanan oyun yine ölüm sayılır (tur 51667317675)."""
    lines = {
        "main": [
            "15.000  6614  6614 I SDL     : gürültü",
            "15.000  6614  6614 I Process : Sending signal. PID: 6614 SIG: 9",
        ],
        "events": [
            f"10.000   553   583 I am_proc_start: [0,6614,10192,{PKG},top-activity,{{}}]",
            f"15.050   553  2122 I am_proc_died: [0,6614,{PKG},0,2]",
        ],
    }
    opens = dict.fromkeys(lines, 0)
    reopened = threading.Event()

    def opener(argv: Sequence[str]) -> Any:
        name = "events" if "events" in argv else "main"
        opens[name] += 1
        if all(n >= 2 for n in opens.values()):
            reopened.set()
        return FakeProc(lines[name] if opens[name] == 1 else [])

    hub = LogcatHub(
        FakeAdb(), opener=opener, sleep=lambda s: None, streams={k: STREAMS[k] for k in ("main", "events")}
    )
    hub.start(clear=False)
    assert reopened.wait(5)
    hub.stop()
    fed = hub.drain_lines()
    assert not any("gürültü" in line for _, line in fed)
    assembler = EventAssembler(PKG)
    for stream, line in fed:
        assembler.feed(stream, line)
    assert assembler.poll(30.0) == []
