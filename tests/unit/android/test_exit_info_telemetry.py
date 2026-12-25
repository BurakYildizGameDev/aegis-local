"""exit_info.py ve telemetry.py ayrıştırıcıları."""

from __future__ import annotations

from dataclasses import replace

import pytest

from aegis.core.models import DeviceEvent, DeviceEventType
from aegis.drivers.android.exit_info import (
    ExitRecord,
    enrich_process_death,
    fetch,
    parse_exit_info,
    record_for,
)
from aegis.drivers.android.telemetry import (
    CpuSampler,
    median,
    parse_activity_records,
    parse_epoch_ns,
    parse_meminfo,
    parse_proc_stat,
)

from .fakes import FakeAdb, done, fixture

PKG = "com.aegis.target"


def test_exit_info_api34_real_capture() -> None:
    records = parse_exit_info(fixture("dumpsys_exit_info_api34.txt"), PKG)
    assert [(r.pid, r.reason) for r in records] == [
        (4727, "SIGNALED"),
        (4665, "USER_REQUESTED"),
        (4586, "USER_REQUESTED"),
        (4514, "USER_REQUESTED"),
        (4441, "CRASH_NATIVE"),
        (4315, "USER_REQUESTED"),
        (4125, "CRASH"),
    ]
    kill9, stop = records[0], records[1]
    assert (kill9.status, kill9.description, kill9.subreason) == (9, "", "UNKNOWN")
    assert stop.subreason == "FORCE STOP"
    assert stop.description == "stop com.aegis.target due to from pid 4707"
    crash = records[-1]
    assert (crash.pss_kb, crash.rss_kb, crash.timestamp) == (66 * 1024, 176 * 1024, "2026-12-09 20:29:26.533")
    assert crash.is_crash
    assert crash.extra["state"] == "empty"
    assert "realUid" in crash.extra


def test_exit_info_tolerant_api33() -> None:
    records = parse_exit_info(fixture("dumpsys_exit_info_api33.txt"), PKG)
    assert [r.pid for r in records] == [7311, 7204, 7150, 7101]  # başka paket elendi
    low, anr, other, future = records
    assert (low.reason, low.pss_kb, low.description) == ("LOW_MEMORY", 412 * 1024, "lmkd")
    assert anr.reason == "ANR"
    assert anr.description == "user request after error: Input dispatching timed out"
    assert other.process == "com.aegis.target:remote"
    assert other.extra["newField"] == "42"
    assert other.pss_kb == 12
    assert future.reason == "FUTURE_REASON"  # bilinmeyen kod: metinden
    assert len(parse_exit_info(fixture("dumpsys_exit_info_api33.txt"))) == 5
    assert parse_exit_info("garbage") == []
    assert record_for(records, None) is None


def test_fetch(tmp_path: object) -> None:
    adb = FakeAdb()
    adb.shell_handler = lambda argv: done(fixture("dumpsys_exit_info_api34.txt"))
    records = fetch(adb, PKG)
    assert records is not None
    assert len(records) == 7
    adb.shell_handler = lambda argv: done("", rc=1)
    assert fetch(adb, PKG) is None
    adb.shell_handler = lambda argv: done("Unknown command: exit-info\n")
    assert fetch(adb, PKG) is None
    from aegis.core.errors import DriverError

    adb.fail_on = lambda args: DriverError("koptu")
    assert fetch(adb, PKG) is None


def _death(pid: int) -> DeviceEvent:
    return DeviceEvent(
        type=DeviceEventType.PROCESS_DIED,
        timestamp=1.0,
        pid=pid,
        summary="öldü",
        metadata={"source": "pidof"},
    )


@pytest.mark.parametrize(
    ("pid", "expected"),
    [
        (4125, DeviceEventType.CRASH_MANAGED),
        (4441, DeviceEventType.CRASH_NATIVE),
        (4727, DeviceEventType.PROCESS_DIED),
        (9999, DeviceEventType.PROCESS_DIED),
    ],
)
def test_enrich_process_death(pid: int, expected: DeviceEventType) -> None:
    records = parse_exit_info(fixture("dumpsys_exit_info_api34.txt"), PKG)
    event = enrich_process_death(_death(pid), records)
    assert event is not None
    assert event.type is expected
    if pid == 4441:
        assert event.metadata["signal"] == "SIGABRT"
        assert event.metadata["source"] == "exit_info"
        assert event.summary == "exit-info: CRASH_NATIVE (crash)"
    if pid == 9999:
        assert event == _death(9999)


def test_exit_info_marks_background_start_refusal() -> None:
    records = parse_exit_info(fixture("dumpsys_exit_info_api34.txt"), PKG)
    crash = replace(records[-1], raw="Caused by: android.app.BackgroundServiceStartNotAllowedException")
    event = enrich_process_death(_death(crash.pid or 0), [crash])

    assert event is not None
    assert event.type is DeviceEventType.CRASH_MANAGED
    assert event.metadata["background_start_refused"] is True


def test_enrich_benign_and_low_memory() -> None:
    assert (
        enrich_process_death(_death(4665), parse_exit_info(fixture("dumpsys_exit_info_api34.txt"), PKG))
        is None
    )
    api33 = parse_exit_info(fixture("dumpsys_exit_info_api33.txt"), PKG)
    oom = enrich_process_death(_death(7311), api33)
    assert oom is not None
    assert oom.type is DeviceEventType.OOM_KILL
    assert oom.metadata["exit_reason"] == "LOW_MEMORY"
    anr = enrich_process_death(_death(7204), api33)
    assert anr is not None
    assert anr.type is DeviceEventType.ANR
    trimmed = ExitRecord(pid=4665, reason="OTHER", reason_code=13, description="too many empty")
    assert enrich_process_death(_death(4665), [trimmed]) is None
    for code, reason in (
        (8, "PERMISSION_CHANGE"),
        (12, "DEPENDENCY_DIED"),
    ):  # süreci Android bitirdi (kör tur)
        by_system = ExitRecord(pid=4665, reason=reason, reason_code=code, description="")
        assert enrich_process_death(_death(4665), [by_system]) is None
    other = ExitRecord(pid=4665, reason="OTHER", reason_code=13, description="depends on provider x")
    assert enrich_process_death(_death(4665), [other]) is not None


def test_meminfo() -> None:
    base = parse_meminfo(fixture("meminfo_api34.txt"))
    assert base is not None
    assert (base.pid, base.total_pss_kb, base.total_rss_kb) == (4125, 66376, 177856)
    assert (base.java_heap_kb, base.native_heap_kb) == (10088, 13372)
    assert (base.activities, base.views, base.app_contexts, base.webviews) == (2, 21, 8, 0)
    leak = parse_meminfo(fixture("meminfo_api34_leak.txt"))
    assert leak is not None
    assert leak.activities == 6  # T05: 4 ziyaret, 4 sızan Activity
    assert base.metrics()["activities"] == 2.0
    assert parse_meminfo("No process found for: com.aegis.target\n") is None
    old = parse_meminfo("** MEMINFO in pid 1 [x] **\n        TOTAL    5000    4000\n")
    assert old is not None
    assert (old.total_pss_kb, old.java_heap_kb, old.activities) == (5000, None, None)
    assert "java_heap_kb" not in old.metrics()


def test_proc_stat_and_cpu() -> None:
    stat = parse_proc_stat(fixture("proc_stat.txt"))
    assert stat is not None
    assert (stat.pid, stat.comm, stat.state, stat.utime, stat.stime, stat.threads, stat.starttime) == (
        4125,
        "om.aegis.target",
        "S",
        93,
        257,
        25,
        4934,
    )
    tricky = parse_proc_stat("77 (a) b (c)) R " + " ".join(["0"] * 10) + " 5 6 0 0 0 0 3 0 99")
    assert tricky is not None
    assert (tricky.comm, tricky.ticks, tricky.threads) == ("a) b (c)", 11, 3)
    assert parse_proc_stat("") is None
    assert parse_proc_stat("garbage") is None
    assert parse_proc_stat("1 (x) S 1 2") is None

    sampler = CpuSampler(cores=4)
    assert sampler.sample(stat, 10.0) is None
    later = parse_proc_stat(fixture("proc_stat.txt").replace(" 93 257 ", " 193 257 "))
    assert later is not None
    assert sampler.sample(later, 11.0) == pytest.approx(100.0)
    assert sampler.normalized(100.0) == pytest.approx(25.0)
    assert sampler.normalized(None) is None
    assert sampler.sample(later, 11.0) is None  # geçen süre 0
    restarted = parse_proc_stat(fixture("proc_stat.txt").replace(" 4934 ", " 9999 "))
    assert restarted is not None
    assert sampler.sample(restarted, 12.0) is None  # yeni süreç: sıfırlandı
    sampler.reset()
    assert sampler.sample(stat, 13.0) is None


def test_epoch_and_median() -> None:
    assert parse_epoch_ns("1796848265660573800\n") == pytest.approx(1796848265.6605738)
    assert parse_epoch_ns("1796848265N") == 1796848265.0
    assert parse_epoch_ns("1796848265") == 1796848265.0
    assert parse_epoch_ns("date: bad format") is None
    assert parse_epoch_ns("") is None
    assert median([3.0, 1.0, 2.0]) == 2.0
    assert median([4.0, 1.0]) == 2.5


def test_exit_info_api30_one_field_per_line() -> None:
    """API 30 (gerçek yakalama): her alan ayrı satırda, `subreason` yok."""
    records = parse_exit_info(fixture("dumpsys_exit_info_api30.txt"), PKG)
    assert [(r.pid, r.reason) for r in records] == [
        (5984, "USER_REQUESTED"),
        (5871, "USER_REQUESTED"),
        (5751, "ANR"),
        (5683, "USER_REQUESTED"),
        (5602, "CRASH_NATIVE"),
        (5478, "USER_REQUESTED"),
        (3327, "CRASH"),
    ]
    first, anr, native = records[0], records[2], records[4]
    assert first.description == "stop com.aegis.target due to from pid 6059"
    assert first.subreason == ""
    assert anr.description == "user request after error"
    assert (native.status, native.timestamp) == (6, "2026-12-09 21:14:49.830")
    assert records[1].pss_kb == 48 * 1024


def test_meminfo_api30() -> None:
    mem = parse_meminfo(fixture("meminfo_api30.txt"))
    assert mem is not None
    assert (mem.pid, mem.total_pss_kb, mem.java_heap_kb, mem.native_heap_kb) == (3327, 69103, 12220, 13588)
    assert (mem.activities, mem.views) == (2, 21)


def test_activity_records_counts_only_the_package_and_rejects_unknown_format() -> None:
    text = (
        "* Hist #2: ActivityRecord{a1 u0 com.x/.B t5}\n"
        "  * Hist  #1: ActivityRecord{b2 u0 com.x.other/.A t6}\n"  # önek aynı, paket başka
        "* Hist #0: ActivityRecord{c3 u0 com.x/.A t5}\n"
    )
    assert parse_activity_records(text, "com.x") == 2
    assert parse_activity_records(text, "com.y") == 0
    assert parse_activity_records("ACTIVITY MANAGER ACTIVITIES\n", "com.x") is None
