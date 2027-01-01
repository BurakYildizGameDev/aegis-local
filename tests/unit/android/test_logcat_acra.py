"""EventAssembler ACRA çökme kayıtları için birim testleri."""

from __future__ import annotations

import pytest

from aegis.core.models import DeviceEventType
from aegis.core.textsearch import AhoCorasick
from aegis.drivers.android.logcat import DEDUP_WINDOW_S, HOLD_S, EventAssembler, _main_filter

PKG = "com.aegis.target"
EXC_LINE = "java.lang.ClassCastException: Uri cannot be cast"
FRAME_LINE = "\tat com.aegis.target.Edit.fill(Edit.kt:481)"


def _acra_lines(
    ts: float = 100.0,
    pid: int = 8454,
    package: str = PKG,
    header: str | None = None,
    body: tuple[str, ...] = (EXC_LINE, FRAME_LINE),
) -> list[str]:
    first = header or f"ACRA caught a ClassCastException for {package}"
    return [f"  {ts:.3f}  {pid}  8526 E ACRA    : {msg}" for msg in (first, *body)]


def _fatal_lines(ts: float = 100.0, pid: int = 8454) -> list[str]:
    rows = (
        "FATAL EXCEPTION: main",
        f"Process: {PKG}, PID: {pid}",
        EXC_LINE,
        FRAME_LINE,
    )
    return [f"  {ts:.3f}  {pid}  {pid} E AndroidRuntime: {row}" for row in rows]


def test_acra_alone_emits_after_hold() -> None:
    """Yalnız ACRA kaydı HOLD_S dolana dek bekler, dolunca tek CRASH_MANAGED üretir."""
    assembler = EventAssembler(PKG)
    assembler.feed_many("main", _acra_lines(ts=100.0))

    assert assembler.poll(100.0 + HOLD_S - 0.1) == []
    assert assembler.crash_pending() is True
    assert assembler.pending() is True

    [event] = assembler.poll(100.0 + HOLD_S)
    assert event.type is DeviceEventType.CRASH_MANAGED
    assert event.pid == 8454
    assert event.summary == EXC_LINE
    assert event.metadata["source"] == "acra"
    assert event.metadata["process"] == PKG
    assert event.metadata["exception"] == "java.lang.ClassCastException"
    assert event.metadata["root_exception"] == "java.lang.ClassCastException"
    assert "ACRA caught" not in event.raw
    assert FRAME_LINE in event.raw
    assert assembler.crash_pending() is False
    assert assembler.pending() is False


@pytest.mark.parametrize(
    ("causes", "root_exception", "count"),
    [
        (
            ("Caused by: java.lang.IllegalStateException: bad state",),
            "java.lang.IllegalStateException",
            1,
        ),
        (
            (
                "Caused by: java.lang.IllegalStateException: middle",
                "Caused by: java.io.IOException: disk full",
            ),
            "java.io.IOException",
            2,
        ),
    ],
)
def test_acra_caused_by_extracts_innermost_root(
    causes: tuple[str, ...], root_exception: str, count: int
) -> None:
    """Caused by zincirinde en içteki neden root_exception, zincir uzunluğu caused_by olur."""
    body: list[str] = ["java.lang.RuntimeException: outer", FRAME_LINE]
    for cause in causes:
        body.extend((cause, FRAME_LINE))
    assembler = EventAssembler(PKG)
    assembler.feed_many(
        "main",
        _acra_lines(header=f"ACRA caught a RuntimeException for {PKG}", body=tuple(body)),
    )
    [event] = assembler.poll(100.0 + HOLD_S)
    assert event.metadata["exception"] == "java.lang.RuntimeException"
    assert event.metadata["root_exception"] == root_exception
    assert event.metadata["caused_by"] == count


@pytest.mark.parametrize(
    ("acra_first", "delta"),
    [(False, 0.2), (True, 0.2), (True, DEDUP_WINDOW_S)],
)
def test_acra_deduped_with_fatal_exception(acra_first: bool, delta: float) -> None:
    """Aynı pid ve pencere içindeki FATAL EXCEPTION ile ACRA tek crash_buffer olayı üretir."""
    assembler = EventAssembler(PKG)
    if acra_first:
        assembler.feed_many("main", _acra_lines(ts=100.0))
        first = assembler.poll(100.6)
        assembler.feed_many("crash", _fatal_lines(ts=100.0 + delta))
    else:
        assembler.feed_many("crash", _fatal_lines(ts=100.0))
        first = assembler.poll(100.6)
        assembler.feed_many("main", _acra_lines(ts=100.0 + delta))
    [event] = first + assembler.poll(100.0 + delta + HOLD_S + 1.0)
    assert event.type is DeviceEventType.CRASH_MANAGED
    assert event.pid == 8454
    assert event.metadata["source"] == "crash_buffer"
    assert not assembler.pending()


@pytest.mark.parametrize(
    ("fatal_pid", "fatal_ts", "acra_ts"),
    [
        (9001, 100.0, 100.0),
        (8454, 100.0, 100.0 + DEDUP_WINDOW_S + 0.5),
        (8454, 100.0 + DEDUP_WINDOW_S + 0.5, 100.0),
    ],
)
def test_acra_and_fatal_stay_separate_when_pid_or_time_differs(
    fatal_pid: int, fatal_ts: float, acra_ts: float
) -> None:
    """Farklı pid ya da 2 saniyeden uzak FATAL EXCEPTION ve ACRA iki ayrı olay üretir."""
    assembler = EventAssembler(PKG)
    assembler.feed_many("crash", _fatal_lines(ts=fatal_ts, pid=fatal_pid))
    assembler.feed_many("main", _acra_lines(ts=acra_ts, pid=8454))
    events = assembler.poll(max(fatal_ts, acra_ts) + HOLD_S + 1.0)
    assert len(events) == 2
    assert {event.metadata["source"] for event in events} == {"crash_buffer", "acra"}


@pytest.mark.parametrize("am_first", [False, True])
def test_acra_deduped_with_am_crash(am_first: bool) -> None:
    """Aynı pid'li am_crash ile ACRA birleşerek tek CRASH_MANAGED olayı üretir."""
    assembler = EventAssembler(PKG)
    am_line = (
        "  100.100   543   600 I am_crash: "
        f"[8454,0,{PKG},1,java.lang.ClassCastException,Uri cannot be cast,Edit.kt,481,0]"
    )
    if am_first:
        assembler.feed("events", am_line)
        assembler.feed_many("main", _acra_lines(ts=100.0))
    else:
        assembler.feed_many("main", _acra_lines(ts=100.0))
        assembler.feed("events", am_line)
    [event] = assembler.poll(100.0 + HOLD_S + 1.0)
    assert event.type is DeviceEventType.CRASH_MANAGED
    assert event.pid == 8454
    assert event.metadata["confirmed_by"] == ["am_crash"]
    assert not assembler.pending()


@pytest.mark.parametrize(
    "lines",
    [
        _acra_lines(package="com.baska.app"),
        [
            f"  100.000  8454  8526 I ACRA    : ACRA is enabled for {PKG}, initializing...",
            f"  100.200  8454  8526 I ACRA    : Sending report /data/user/0/{PKG}/app_ACRA/1.stacktrace",
        ],
    ],
)
def test_acra_ignores_other_package_and_non_crash_lines(lines: list[str]) -> None:
    """Başka paketin ACRA kaydı ve çökme dışı ACRA satırları olay üretmez."""
    assembler = EventAssembler(PKG)
    assembler.feed_many("main", lines)
    assert assembler.poll(100.0 + HOLD_S + 1.0, force=True) == []
    assert not assembler.pending()


def test_acra_recognizes_indefinite_article_an() -> None:
    """'ACRA caught an <İstisna> for <paket>' biçimi de çökme olarak tanınır."""
    assembler = EventAssembler(PKG)
    lines = _acra_lines(
        header=f"ACRA caught an IllegalStateException for {PKG}",
        body=("java.lang.IllegalStateException: illegal state", FRAME_LINE),
    )
    assembler.feed_many("main", lines)
    [event] = assembler.poll(100.0 + HOLD_S)
    assert event.type is DeviceEventType.CRASH_MANAGED
    assert event.pid == 8454
    assert event.metadata["source"] == "acra"
    assert event.metadata["exception"] == "java.lang.IllegalStateException"
    assert event.metadata["root_exception"] == "java.lang.IllegalStateException"


@pytest.mark.parametrize("with_self_kill", [True, False])
def test_acra_with_self_kill_and_proc_died_emits_single_event(with_self_kill: bool) -> None:
    """ACRA ardından gelen kendini öldürme ve am_proc_died ayrıca PROCESS_DIED üretmez."""
    assembler = EventAssembler(PKG)
    assembler.feed_many("main", _acra_lines(ts=100.0))
    if with_self_kill:
        assembler.feed("main", "  100.050  8454  8526 I Process : Sending signal. PID: 8454 SIG: 9")
    assembler.feed("events", f"  100.100   543   600 I am_proc_died: [0,8454,{PKG},0,2]")
    events = assembler.poll(100.0 + HOLD_S + 1.0) + assembler.poll(110.0, force=True)
    assert len(events) == 1
    assert events[0].type is DeviceEventType.CRASH_MANAGED
    assert events[0].pid == 8454
    assert not assembler.pending()


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        (f"  100.000  8454  8526 E ACRA    : ACRA caught a ClassCastException for {PKG}", True),
        (f"  100.000  8454  8526 E ACRA    : {EXC_LINE}", True),
        ("  100.000  8454  8526 D MainActivity: onCreate", False),
        ("  100.000  8454  8526 I OkHttp  : GET /items 200", False),
    ],
)
def test_main_filter_for_acra_lines(line: str, expected: bool) -> None:
    """_main_filter ACRA satırını geçirir, ACRA içermeyen sıradan satırı eler."""
    assert _main_filter(line, AhoCorasick(())) is expected


def test_acra_poll_force_emits_immediately() -> None:
    """force=True ile poll bekleme süresini doldurmadan ACRA olayını hemen verir."""
    assembler = EventAssembler(PKG)
    assembler.feed_many("main", _acra_lines(ts=100.0))
    [event] = assembler.poll(100.0, force=True)
    assert event.type is DeviceEventType.CRASH_MANAGED
    assert event.pid == 8454
    assert event.metadata["source"] == "acra"
    assert not assembler.crash_pending()
    assert not assembler.pending()
