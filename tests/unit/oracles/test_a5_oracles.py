"""A5 oracle'ları: ANR, süreç ölümü/OOM, bellek trendi, CPU kilidi, çökme anahtar yedekleri."""

from __future__ import annotations

from typing import Any

import pytest

from aegis.core.events import RunEvent
from aegis.core.findings import Confidence, FindingCandidate
from aegis.oracles.anr import DIALOG_AFTER_LOG_S, DIALOG_GRACE_S, AnrOracle
from aegis.oracles.cpu_hang import CpuHangOracle
from aegis.oracles.crash import CrashOracle
from aegis.oracles.memory_trend import MemoryTrendOracle, linear_fit
from aegis.oracles.process_death import ProcessDeathOracle

from .test_crash import Ctx

_seq = 0


def ev(kind: str, ts: float = 1.0, **data: Any) -> RunEvent:
    global _seq
    _seq += 1
    return RunEvent(seq=_seq, ts=ts, kind=kind, data=data)


def dev(type_: str, ts: float = 1.0, raw: str = "", summary: str = "s", **meta: Any) -> RunEvent:
    return ev(
        "device_event",
        ts,
        event={"type": type_, "raw": raw, "summary": summary, "pid": 7, "timestamp": ts, "metadata": meta},
    )


def screen(window: str, hash_: str = "s:1", target: bool = True, ts: float = 1.0) -> RunEvent:
    return ev("screen_observed", ts, screen_hash=hash_, window_name=window, is_target_app=target)


def tele(
    ts: float, memory: int | None = None, pid: int = 1, alive: bool = True, **metrics: float
) -> RunEvent:
    snapshot = {
        "timestamp": ts,
        "process_alive": alive,
        "pid": pid,
        "in_foreground": True,
        "memory_kb": memory,
        "cpu_percent": metrics.pop("cpu", None),
        "metrics": metrics,
    }
    return ev("telemetry", ts, snapshot=snapshot)


# ---------------------------------------------------------------- ANR
def test_anr_event_and_activity_key() -> None:
    oracle = AnrOracle()
    [c] = oracle.on_event(
        Ctx(),
        dev(
            "anr",
            reason="Input dispatching timed out (… Waited 5003ms for MotionEvent)",
            activity="com.t/.HeavyActivity",
            source="activity_manager",
        ),
    )
    assert c.rule_id == "STAB-ANR-001"
    assert c.fingerprint_key == "input|com.t/.HeavyActivity"
    assert c.confidence is Confidence.CONFIRMED
    assert "ANR, input" in c.title


def test_anr_fake_driver_stack_key() -> None:
    raw = (
        '"main" prio=5 tid=1 Sleeping\n'
        "  at java.lang.Thread.sleep(Native method)\n  at com.t.HomeScreen.onTap(F.kt:1)\n"
    )
    [c] = AnrOracle().on_event(Ctx(), dev("anr", raw=raw, summary="ANR in com.t (Home)"))
    assert c.fingerprint_key == "other|java.lang.Thread.sleep|com.t.HomeScreen.onTap"


def test_anr_dialog_suppressed_when_log_event_seen() -> None:
    oracle = AnrOracle()
    ctx = Ctx()
    assert len(oracle.on_event(ctx, dev("anr", ts=10.0, reason="Input dispatching timed out"))) == 1
    assert oracle.on_event(ctx, dev("system_dialog", ts=12.0, dialog="app_anr", package="com.t")) == []
    assert oracle.on_event(ctx, ev("action_performed", ts=40.0)) == []
    assert oracle.finalize(ctx) == []


def test_anr_dialog_read_late_belongs_to_the_logged_anr() -> None:
    """Gerçek uygulama turu (myexpenses): donma loga 580., diyalog 600. saniyede düştü; iki bulgu çıktı."""
    oracle = AnrOracle()
    ctx = Ctx()
    assert len(oracle.on_event(ctx, dev("anr", ts=580.0, reason="Input dispatching timed out"))) == 1
    assert oracle.on_event(ctx, dev("system_dialog", ts=600.0, dialog="app_anr", package="com.t")) == []
    assert oracle.finalize(ctx) == []
    late = 580.0 + DIALOG_AFTER_LOG_S + 1  # bir dakikadan sonraki diyalog başka bir donma
    oracle.on_event(ctx, dev("system_dialog", ts=late, dialog="app_anr", package="com.t"))
    assert len(oracle.finalize(ctx)) == 1


def test_anr_dialog_alone_emits_after_grace_or_at_finalize() -> None:
    oracle = AnrOracle()
    ctx = Ctx()
    assert oracle.on_event(ctx, dev("system_dialog", ts=5.0, dialog="app_anr", package="com.t")) == []
    assert oracle.on_event(ctx, dev("system_dialog", ts=6.0, dialog="app_anr", package="com.t")) == []
    [c] = oracle.on_event(ctx, ev("action_performed", ts=5.0 + DIALOG_GRACE_S))
    assert c.fingerprint_key == "other|com.t"
    assert c.extra["source"] == "system_dialog"
    second = AnrOracle()
    second.on_event(ctx, dev("system_dialog", ts=1.0, dialog="app_anr", package="com.t"))
    assert [c.rule_id for c in second.finalize(ctx)] == ["STAB-ANR-001"]
    # Diyalogdan sonra log olayı gelirse diyalog düşer, olay bulgusu kalır.
    third = AnrOracle()
    third.on_event(ctx, dev("system_dialog", ts=1.0, dialog="app_anr", package="com.t"))
    assert len(third.on_event(ctx, dev("anr", ts=2.0, reason="Input dispatching timed out"))) == 1
    assert third.finalize(ctx) == []
    assert AnrOracle().on_event(ctx, dev("system_dialog", dialog="permission")) == []


def test_anr_dialog_of_another_app_is_not_a_finding() -> None:
    """A17 3. tur: "Pixel Launcher isn't responding" hedef uygulamanın ANR'si değil."""
    oracle = AnrOracle()
    ctx = Ctx()
    oracle.on_event(ctx, dev("system_dialog", ts=1.0, dialog="app_anr", package="android", other_app=True))
    assert oracle.on_event(ctx, ev("action_performed", ts=1.0 + DIALOG_GRACE_S)) == []
    assert oracle.finalize(ctx) == []


# ---------------------------------------------------------------- süreç ölümü
def test_unexplained_death_uses_last_window() -> None:
    oracle = ProcessDeathOracle()
    ctx = Ctx()
    oracle.on_event(ctx, screen(".EditorActivity"))
    oracle.on_event(ctx, screen("com.android.launcher", target=False))  # hedef dışı: pencere değişmez
    [c] = oracle.on_event(
        ctx, dev("process_died", source="am_proc_died", exit_reason="SIGNALED", exit_status=9)
    )
    assert (c.rule_id, c.confidence, c.fingerprint_key) == (
        "STAB-DEATH-001",
        Confidence.LIKELY,
        "SIGNALED|.EditorActivity",
    )
    assert "exit-info: SIGNALED" in c.description
    [bare] = ProcessDeathOracle().on_event(ctx, dev("process_died", source="pidof"))
    assert bare.fingerprint_key == "UNKNOWN|?"
    assert "exit-info yok" in bare.description


def test_oom_from_event_or_exit_reason() -> None:
    ctx = Ctx()
    [a] = ProcessDeathOracle().on_event(ctx, dev("oom_kill", source="am_kill", reason="lmk"))
    assert (a.rule_id, a.confidence, a.fingerprint_key) == ("STAB-OOM-001", Confidence.CONFIRMED, "oom|?")
    [b] = ProcessDeathOracle().on_event(ctx, dev("process_died", exit_reason="LOW_MEMORY"))
    assert b.rule_id == "STAB-OOM-001"
    assert ProcessDeathOracle().on_event(ctx, dev("crash_managed")) == []
    assert ProcessDeathOracle().on_event(ctx, ev("telemetry")) == []


# ---------------------------------------------------------------- çökme yedek anahtarları
def test_crash_key_fallbacks_without_stack() -> None:
    ctx = Ctx()
    [managed] = CrashOracle().on_event(
        ctx, dev("crash_managed", raw="", exception="java.lang.IllegalStateException", source="am_crash")
    )
    assert managed.fingerprint_key == "java.lang.IllegalStateException"
    assert managed.extra["source"] == "am_crash"
    [native] = CrashOracle().on_event(ctx, dev("crash_native", raw="timestamp=…", signal="SIGABRT"))
    assert native.fingerprint_key == "SIGABRT"
    [unknown] = CrashOracle().on_event(ctx, dev("crash_managed", raw=""))
    assert unknown.fingerprint_key == "unknown"


# ---------------------------------------------------------------- bellek
def test_linear_fit() -> None:
    slope, r2 = linear_fit([(0, 0), (1, 2), (2, 4)])
    assert (slope, r2) == (pytest.approx(2.0), pytest.approx(1.0))
    assert linear_fit([(1, 5), (1, 6)]) == (0.0, 0.0)
    assert linear_fit([(0, 3), (1, 3)]) == (0.0, 0.0)


def test_memory_trend_after_min_samples() -> None:
    oracle = MemoryTrendOracle()
    ctx = Ctx()
    # 30 sn'de bir, dakikada 4 MB
    assert not [c for i in range(20) for c in oracle.on_event(ctx, tele(i * 30.0, 100_000 + i * 2048))]
    [c] = oracle.finalize(ctx)  # karar süreç bitince
    assert (c.rule_id, c.confidence, c.fingerprint_key) == (
        "PERF-MEM-001",
        Confidence.POSSIBLE,
        "memory_trend",
    )
    # Isınma (ilk 120 sn) sayılmaz; 12. örnekte pencere 330 sn'yi kapsıyor.
    assert c.extra["samples"] == 12
    assert c.extra["slope_kb_per_min"] == pytest.approx(4096, rel=1e-3)
    assert len(c.related_seqs) == 12
    assert oracle.finalize(ctx) == []  # bir kez


def test_memory_trend_says_what_grew() -> None:
    def described(screens: int) -> str:
        oracle, ctx = MemoryTrendOracle(), Ctx()
        for i in range(20):
            heaps = {"java_heap_kb": 10_240 + i * 1024, "native_heap_kb": 20_480}
            counts = {"activities": 1 + i * screens, "activity_records": 1, "gc_forced": 1.0}
            snapshot = {
                "timestamp": i * 30.0,
                "process_alive": True,
                "pid": 1,
                "memory_kb": 100_000 + i * 9000,
            }
            event = ev("telemetry", i * 30.0, snapshot={**snapshot, "metrics": {**heaps, **counts}})
            oracle.on_event(ctx, event.model_copy(update={"seq": i + 1}))
        return next(c.description for c in oracle.finalize(ctx) if c.rule_id == "PERF-MEM-001")

    # Isınmadan sonraki ilk örnek 4., bulguyu üreten 15.
    assert "Java belleği 14 → 25 MB, yerel (native) bellek 20 → 20 MB." in described(0)
    assert "kapatılmış ekran" not in described(0)
    assert "kapatılmış ekran sayısı 4 → 14 oldu" in described(1)


def trend(*processes: list[int], every: float = 10.0) -> list[str]:
    """Süreçlerin bellek serisi (MB) → koşu sonunda bildirilen kurallar."""
    oracle, ctx, now, found = MemoryTrendOracle(), Ctx(), 0.0, []
    for pid, series in enumerate(processes, start=1):
        for mb in series:
            found += oracle.on_event(ctx, tele(now, mb * 1024, pid=pid))
            now += every
    return [c.rule_id for c in found + oracle.finalize(ctx)]


def test_growth_that_stops_after_it_was_noticed_is_not_reported() -> None:
    """Kör tur, GrooveForge: 114 → 191 MB, son iki dakikada değişmedi (ADR 0070)."""
    growing = [100 + 2 * i for i in range(60)]
    assert trend(growing) == ["PERF-MEM-001"]
    assert trend(growing + [220] * 14) == []


def test_level_reached_by_a_fresh_process_is_not_a_leak() -> None:
    growing = [100 + 2 * i for i in range(60)]
    assert trend(growing, [70, 140, 200, 219]) == []
    assert trend(growing, [70, 100, 120, 130]) == ["PERF-MEM-001"]  # yeni süreç çok aşağıda


def test_memory_trend_ignores_warmup_and_short_windows() -> None:
    """A17: bulguların çoğu açılıştan sonraki ilk dakikadaki 12 örnekten geliyordu."""
    ctx = Ctx()
    warmup = MemoryTrendOracle()
    out = [c for i in range(12) for c in warmup.on_event(ctx, tele(i * 5.0, 100_000 + i * 4096))]
    out += [c for i in range(12) for c in warmup.on_event(ctx, tele(130.0 + i * 30, 150_000))]
    assert out + warmup.finalize(ctx) == []  # artış yalnızca ısınmada, sonrası düz
    short = MemoryTrendOracle()
    short.on_event(ctx, tele(0.0, 100_000))
    # Isınmadan sonra 12 örnek, ama yalnızca 2 dakikaya yayılmış: henüz trend sayılmaz.
    assert not [c for i in range(12) for c in short.on_event(ctx, tele(120.0 + i * 10, 100_000 + i * 2048))]
    assert short.finalize(ctx) == []
    restarted = MemoryTrendOracle()
    restarted.on_event(ctx, tele(0.0, 100_000))
    # Yeni süreç: ısınma onun ilk örneğinden sayılır.
    assert not [c for i in range(12) for c in restarted.on_event(ctx, tele(500.0 + i * 5, 1000 * i, pid=2))]
    assert restarted.finalize(ctx) == []


def test_memory_trend_ignores_flat_noisy_restart_and_old_samples() -> None:
    ctx = Ctx()
    flat = MemoryTrendOracle()
    assert not [c for i in range(40) for c in flat.on_event(ctx, tele(i * 15.0, 100_000 + (i % 2) * 5000))]
    assert flat.finalize(ctx) == []
    restart = MemoryTrendOracle()
    out = []
    for i in range(40):  # her 6 örnekte süreç yeniden başlıyor: pencere hiç 12'ye ulaşmaz
        out += restart.on_event(ctx, tele(i * 15.0, 100_000 + i * 2048, pid=i // 6))
    assert out + restart.finalize(ctx) == []
    sparse = MemoryTrendOracle()
    out = []
    for i in range(14):  # 11 dakika aralık: pencere hep 1 örnek
        out += sparse.on_event(ctx, tele(i * 660.0, 100_000 + i * 50_000))
    assert out + sparse.finalize(ctx) == []
    assert MemoryTrendOracle().on_event(ctx, tele(1.0, None, alive=False)) == []


def held(oracle: MemoryTrendOracle, ctx: Ctx, counts: list[int], pid: int = 1, records: int = 0) -> list:
    """GC zorlanmış örnekler (canlı Activity, yığın kaydı); dönen adaylar."""
    return [
        c
        for n in counts
        for c in oracle.on_event(
            ctx, tele(1.0, pid=pid, activities=n + records, activity_records=records, gc_forced=1.0)
        )
    ]


def test_activity_leak_judged_at_end_of_process() -> None:
    oracle = MemoryTrendOracle()
    ctx = Ctx()
    out = []
    for window, count in ((".MainActivity", 1), (".MainActivity", 1), (".Leaky", 2), (".Leaky", 3)):
        out += oracle.on_event(ctx, screen(window))
        out += held(oracle, ctx, [count])
    out += oracle.on_event(ctx, screen(".MainActivity"))
    out += held(oracle, ctx, [3])
    assert out == []  # karar süreç bitince
    [c] = oracle.finalize(ctx)
    assert (c.rule_id, c.confidence) == ("PERF-MEM-002", Confidence.POSSIBLE)  # döküm yok
    assert c.fingerprint_key == "activity_leak|.Leaky"  # sayı en çok bu ekrandan sonra arttı
    assert (c.extra["retained"], c.extra["held"], c.extra["base"]) == ([1, 1, 2, 3, 3], 3, 1)
    assert "kapatılan 2 Activity" in c.title
    assert oracle.finalize(ctx) == []  # bir kez


def test_memory_that_grew_and_stopped_is_not_a_trend() -> None:
    """İkinci kör tur, Word Tracer: 63 → 73 MB, son iki dakikada değişmedi."""
    oracle, ctx = MemoryTrendOracle(), Ctx()
    grown = [min(60_000 + i * 700, 74_000) for i in range(60)]
    assert not [c for i, kb in enumerate(grown) for c in oracle.on_event(ctx, tele(120.0 + i * 8, kb))]
    assert oracle.finalize(ctx) == []


def test_growth_that_almost_stopped_is_not_a_trend() -> None:
    """AuraOrbit: iki sıçramadan sonra duran bellek, çöp toplama dalgasıyla eşiği kıl payı geçiyordu."""
    ctx = Ctx()
    oracle = MemoryTrendOracle()
    series = [50_000 + min(i, 40) * 2_200 + max(i - 40, 0) * 200 for i in range(61)]
    assert not [c for i, kb in enumerate(series) for c in oracle.on_event(ctx, tele(120.0 + i * 5, kb))]
    assert oracle.finalize(ctx) == []


@pytest.mark.parametrize(
    ("by_app", "screen_every", "kb_per_sample", "reported"),
    [
        (0, 3, 500, False),  # Moonlight: artış Android'in tuttuğu ekranlar kadar
        (0, 3, 3_000, True),  # ekranların açıklayamayacağı kadar büyük
        (0, 1000, 500, True),  # ekran sayısı artmıyor
        (1, 3, 500, True),  # ekranı uygulama tutuyor
    ],
)
def test_growth_from_screens_held_by_android_is_not_the_apps(
    by_app: int, screen_every: int, kb_per_sample: int, reported: bool
) -> None:
    ctx = Ctx()
    oracle = MemoryTrendOracle()
    found = []
    for i in range(90):
        if i == 5:
            dump = {"name": "activity_holders", "pid": 1, "confirmed": False, "holders": []}
            oracle.on_event(ctx, ev("technical", **dump, held_by_app=by_app, held_by_system=2))
        kept = {"activities": 1 + i // screen_every, "activity_records": 1, "gc_forced": 1.0}
        found += oracle.on_event(ctx, tele(i * 5.0, 50_000 + i * kb_per_sample, **kept))
    found += oracle.finalize(ctx)
    assert ("PERF-MEM-001" in [c.rule_id for c in found]) is reported


@pytest.mark.parametrize(("kb_per_sample", "reported"), [(500, False), (3_000, True)])
def test_growth_from_open_screens_in_the_back_stack_is_not_a_leak(kb_per_sample: int, reported: bool) -> None:
    """kör tur: araç her düğmede yeni ekran açtı, hiçbiri kapanmadı; sızıntı değil."""
    ctx = Ctx()
    oracle = MemoryTrendOracle()
    found = []
    for i in range(90):
        stack = {"activities": 1 + i // 3, "activity_records": 1 + i // 3, "gc_forced": 1.0}
        found += oracle.on_event(ctx, tele(i * 5.0, 50_000 + i * kb_per_sample, **stack))
    found += oracle.finalize(ctx)
    assert ("PERF-MEM-001" in [c.rule_id for c in found]) is reported


def test_one_jump_in_memory_is_not_a_trend() -> None:
    """Üçüncü kör tur, Kakuro: 74 MB düz, bir dakikada 92, sonra yavaşça 96."""
    oracle, ctx = MemoryTrendOracle(), Ctx()
    jump = [74_000 + min(max(i - 20, 0) * 1800, 18_000) + max(i - 30, 0) * 300 for i in range(60)]
    assert not [c for i, kb in enumerate(jump) for c in oracle.on_event(ctx, tele(120.0 + i * 5, kb))]
    assert oracle.finalize(ctx) == []


def test_screens_released_later_are_not_a_leak_in_the_next_process() -> None:
    """Üçüncü kör tur, Letterbox: 3 ekran bir süre tutulup bırakıldı; sonra iki kısa süreç 2 ile bitti."""

    def judged(first: list[int]) -> list[FindingCandidate]:
        oracle, ctx = MemoryTrendOracle(), Ctx()
        for pid, series in enumerate((first, [0, 1, 2], [0, 1, 2]), start=1):
            for count in series:
                oracle.on_event(ctx, screen(".Animals"))
                metrics = {"activities": count, "activity_records": 0, "gc_forced": 1.0}
                oracle.on_event(ctx, tele(1.0, pid=pid, **metrics))
        return oracle.finalize(ctx)

    assert len(judged([0, 0])) == 1
    assert judged([0, 2, 3, 3, 0, 0]) == []


def judged_with(app: int, system: int, pid: int = 7, confirmed: bool = True) -> list[FindingCandidate]:
    """Sayı sızıntı gösteriyor (0 → 3); dökümde `app` ekranı uygulama, `system` ekranı Android tutuyor."""
    oracle, ctx = MemoryTrendOracle(), Ctx()
    path = ["com.t.Prefs.listeners", "com.t.Main$1.this$0"]
    held = [{"activity": ".Main", "by_app": True, "count": app, "path": path}] if app else []
    for retained in (0, 1, 3, 3):
        oracle.on_event(ctx, tele(1.0, pid=7, activities=retained, activity_records=0, gc_forced=1.0))
    data = {"name": "activity_holders", "pid": pid, "holders": held, "confirmed": confirmed}
    counts = {"held_by_app": app, "held_by_system": system}
    oracle.on_event(ctx, RunEvent(seq=90, ts=1, kind="technical", data={**data, **counts}))
    return oracle.finalize(ctx)


def test_heap_dump_decides_whether_the_leak_belongs_to_the_app() -> None:
    """Kör turda birini Android tutuyordu, biri çöptü, ikisi gerçekti (ADR 0061)."""
    [c] = judged_with(app=3, system=0)
    assert c.confidence is Confidence.CONFIRMED
    assert "`com.t.Prefs.listeners → com.t.Main$1.this$0`" in c.description
    assert 90 in c.related_seqs
    assert c.fingerprint_key == "activity_leak|.Main"  # ekranın adı dökümden
    [once] = judged_with(app=3, system=0, confirmed=False)
    assert once.confidence is Confidence.POSSIBLE
    assert judged_with(app=0, system=3) == []
    assert judged_with(app=0, system=0) == []
    [other] = judged_with(app=0, system=0, pid=8)  # başka süreçteki çöp bunu aklamaz
    assert other.confidence is Confidence.POSSIBLE
    assert judged_with(app=0, system=3, pid=8) == []  # ama Android'in tuttuğu biliniyorsa neden aynıdır


@pytest.mark.parametrize(
    ("after_dump", "app", "reported"),
    [([2, 1, 2], 2, True), ([2, 0, 2], 2, False), ([2, 1, 2], 1, False), ([2, 1, 2], 0, False)],
)
def test_one_low_sample_does_not_undo_what_the_heap_dump_proved(
    after_dump: list[int], app: int, reported: bool
) -> None:
    """Ölçüldü (T05, tohum 82): 2, 2, 2, 1, 2 ölçümünden sonra süreç öldü, sızıntı bildirilmedi (ADR 0084)."""
    oracle, ctx = MemoryTrendOracle(), Ctx()
    seqs = iter(range(1, 50))

    def sample(count: int) -> None:
        event = tele(1.0, pid=7, activities=count, activity_records=0, gc_forced=1.0)
        oracle.on_event(ctx, event.model_copy(update={"seq": next(seqs)}))

    for count in (0, 0, 2):
        sample(count)
    path = ["com.t.Prefs.listeners"]
    holders = [{"activity": ".Leaky", "by_app": True, "count": app, "path": path}] if app else []
    data = {"name": "activity_holders", "pid": 7, "holders": holders, "confirmed": True}
    counts = {"held_by_app": app, "held_by_system": 0}
    oracle.on_event(ctx, RunEvent(seq=next(seqs), ts=1, kind="technical", data={**data, **counts}))
    for count in after_dump:
        sample(count)
    found = oracle.finalize(ctx)
    assert [c.fingerprint_key for c in found] == (["activity_leak|.Leaky"] if reported else [])
    if reported:
        assert "Son ölçümde 2, bellek dökümünden beri en az 1" in found[0].description


def test_activity_leak_reported_when_the_process_changes() -> None:
    oracle = MemoryTrendOracle()
    ctx = Ctx()
    oracle.on_event(ctx, screen(".MainActivity"))
    assert held(oracle, ctx, [0, 2, 2]) == []
    [c] = held(oracle, ctx, [0], pid=2)  # yeni süreç: öncekinin serisi değerlendirilir
    assert c.extra["retained"] == [0, 2, 2]
    assert held(oracle, ctx, [0, 3, 3], pid=3) == []  # koşu başına bir kez


def test_leak_baseline_comes_from_the_whole_run() -> None:
    """Ölçüldü (T05, tohum 92): yeni sürecin ilk ölçümü sızıntılı ekrandan sonraya düştü."""
    oracle = MemoryTrendOracle()
    ctx = Ctx()
    held(oracle, ctx, [0, 0, 0])
    held(oracle, ctx, [1, 1, 2, 2], pid=2)
    [c] = oracle.finalize(ctx)
    assert (c.extra["held"], c.extra["base"]) == (2, 0)
    steady = MemoryTrendOracle()  # uygulama hep iki tane tutuyorsa başlangıç değeri de ikidir
    held(steady, ctx, [2, 2, 2])
    held(steady, ctx, [2, 2, 3, 3], pid=2)
    assert steady.finalize(ctx) == []


def _short_process(oracle: MemoryTrendOracle, ctx: Ctx, pid: int, window: str) -> list[Any]:
    """Sızıntı sürecin yalnızca son ölçümünde görülür."""
    oracle.on_event(ctx, screen(".MainActivity"))
    out = held(oracle, ctx, [0, 0], pid=pid)
    oracle.on_event(ctx, screen(window))
    return out + held(oracle, ctx, [2], pid=pid)


def test_leak_seen_last_in_two_processes_is_reported() -> None:
    """Ölçüldü (API 30): uygulama iki kez, ikinci sızıntı ölçümünden önce yeniden başladı; T05 kaçtı."""
    oracle, ctx = MemoryTrendOracle(), Ctx()
    assert _short_process(oracle, ctx, 1, ".Leaky") == []
    assert _short_process(oracle, ctx, 2, ".Leaky") == []
    [c] = oracle.finalize(ctx)
    assert c.fingerprint_key == "activity_leak|.Leaky"
    assert (c.extra["held"], c.extra["base"]) == (2, 0)
    assert "önceki bir süreçte" in c.description


def test_stronger_evidence_later_in_the_run_replaces_the_weak_one() -> None:
    """Ölçüldü (2 saatlik koşu): zayıf kanıt önce bildirilince rapora 123 yerine 2 Activity yazıldı."""
    oracle, ctx = MemoryTrendOracle(), Ctx()
    _short_process(oracle, ctx, 1, ".Leaky")
    _short_process(oracle, ctx, 2, ".Leaky")
    assert held(oracle, ctx, [0, 9, 9], pid=3) == []
    [c] = oracle.finalize(ctx)
    assert c.extra["held"] == 9


def test_single_last_samples_on_different_screens_are_not_a_leak() -> None:
    oracle, ctx = MemoryTrendOracle(), Ctx()
    assert _short_process(oracle, ctx, 1, ".Bir") == []
    assert _short_process(oracle, ctx, 2, ".Iki") == []
    assert oracle.finalize(ctx) == []


def test_leak_is_credited_to_the_leaking_screen_not_the_home_screen() -> None:
    """Ölçüldü: ana ekran her örnekte görülür; 36 raporun 21'inde o yazıyordu."""
    oracle = MemoryTrendOracle()
    ctx = Ctx()
    for windows, count in (
        ((".AnaEkran",), 0),
        ((".Sizinti", ".AnaEkran"), 1),
        ((".Ayarlar", ".AnaEkran"), 1),
        ((".Sizinti", ".AnaEkran"), 2),
        ((".AnaEkran",), 2),
    ):
        for window in windows:
            oracle.on_event(ctx, screen(window))
        held(oracle, ctx, [count])
    [c] = oracle.finalize(ctx)
    assert c.fingerprint_key == "activity_leak|.Sizinti"


def test_transient_retention_is_not_a_leak() -> None:
    """A17 geniş tur: gecikmeli mesajın bir süre tuttuğu Activity'ler sonunda toplanıyor."""
    ctx = Ctx()
    spike = MemoryTrendOracle()
    assert held(spike, ctx, [0, 0, 3, 4, 4, 0, 0]) == []
    assert spike.finalize(ctx) == []
    last = MemoryTrendOracle()  # süreç sıçramadan hemen sonra bitti: tek örnek kalıcılık değil
    held(last, ctx, [0, 0, 0, 3])
    assert last.finalize(ctx) == []
    steady = MemoryTrendOracle()  # baştan beri bir tane: artış değil
    held(steady, ctx, [1, 1, 1, 1])
    assert steady.finalize(ctx) == []
    short = MemoryTrendOracle()
    held(short, ctx, [0, 5])
    assert short.finalize(ctx) == []


def test_activities_in_the_back_stack_are_not_a_leak() -> None:
    """A17: X → Y → X gezintisi yığında Activity bırakır; GC'den sonra da canlıdırlar ama tutulmuyorlar."""
    ctx = Ctx()
    stack = MemoryTrendOracle()
    for live in (1, 2, 3, 4, 4):
        stack.on_event(ctx, tele(1.0, activities=live, activity_records=live, gc_forced=1.0))
    assert stack.finalize(ctx) == []
    leak = MemoryTrendOracle()
    for live in (1, 2, 3, 3):
        leak.on_event(ctx, tele(1.0, activities=live, activity_records=1, gc_forced=1.0))
    [c] = leak.finalize(ctx)
    assert c.extra["retained"] == [0, 1, 2, 2]


def test_activity_count_without_forced_gc_is_not_a_finding() -> None:
    """A17: GC'siz sayı döndürme/geri gezinmeyle art arda artar (toplanmamış Activity'ler)."""
    oracle = MemoryTrendOracle()
    ctx = Ctx()
    oracle.on_event(ctx, screen(".MainActivity"))
    assert not [c for n in (1, 2, 3, 4, 5, 6) for c in oracle.on_event(ctx, tele(1.0, activities=n))]
    assert oracle.finalize(ctx) == []


# ---------------------------------------------------------------- CPU
def test_cpu_hang_three_samples_same_screen() -> None:
    oracle = CpuHangOracle()
    ctx = Ctx()
    oracle.on_event(ctx, screen(".Heavy", "s:a"))
    out = []
    for _ in range(3):
        out += oracle.on_event(ctx, tele(1.0, cpu=24.0, main_thread_cpu_percent=99.0))
    [c] = out
    assert (c.rule_id, c.fingerprint_key, c.extra["cpu_percent"]) == (
        "PERF-CPU-001",
        "cpu_hang|.Heavy",
        [99, 99, 99],
    )
    assert oracle.on_event(ctx, tele(1.0, main_thread_cpu_percent=99.0)) == []  # bir kez


def test_cpu_hang_resets_on_screen_change_or_low_cpu() -> None:
    ctx = Ctx()
    oracle = CpuHangOracle()
    oracle.on_event(ctx, screen(".A", "s:a"))
    oracle.on_event(ctx, tele(1.0, cpu=95.0))
    oracle.on_event(ctx, tele(1.0, cpu=95.0))
    oracle.on_event(ctx, screen(".A", "s:b"))  # UI değişti
    assert oracle.on_event(ctx, tele(1.0, cpu=95.0)) == []
    oracle.on_event(ctx, tele(1.0, cpu=10.0))
    assert oracle.on_event(ctx, tele(1.0, cpu=95.0)) == []
    assert oracle.on_event(ctx, tele(1.0, cpu=95.0)) == []
    assert oracle.on_event(ctx, tele(1.0)) == []  # CPU yok


def _win_hang(**meta: Any) -> RunEvent:
    base = {
        "source": "win32_hung",
        "reason": "Window not responding (6.2s)",
        "activity": "MainWindow",
        "duration_s": 6.2,
        "recovered": True,
        "after_action": "system",
        "after_stress": "theme_change",
        "since_action_s": 1.5,
    }
    return dev("anr", **{**base, **meta})


def test_windows_hang_after_environment_change_that_recovers_is_possible() -> None:
    """(W9b) Tema değişikliğinden hemen sonra başlayıp düzelen kısa takılma: POSSIBLE, bağlamıyla."""
    [c] = AnrOracle().on_event(Ctx(), _win_hang())
    assert c.confidence is Confidence.POSSIBLE
    assert "theme_change sonrası, 6.2 sn'de düzeldi" in c.title
    assert "GPU'suz" in c.description
    assert c.extra["recovered"] is True
    assert c.extra["after_stress"] == "theme_change"


@pytest.mark.parametrize(
    "meta",
    [
        {"recovered": False, "duration_s": 21.0},  # düzelmedi
        {"recovered": None},  # takılıyken öldü
        {"after_stress": "", "after_action": "tap"},  # sıradan dokunma
        {"since_action_s": 30.0},  # çevre değişikliğinden çok sonra
    ],
)
def test_windows_hang_stays_confirmed_otherwise(meta: dict[str, Any]) -> None:
    [c] = AnrOracle().on_event(Ctx(), _win_hang(**meta))
    assert c.confidence is Confidence.CONFIRMED
    assert "sonrası" not in c.title


def test_death_under_arm_translation_is_only_possible() -> None:
    """Llegar: süreç kayıtsız SIGSEGV ile öldü; oyun ARM çevirisiyle çalışıyordu (tur 51670575154)."""
    [plain] = ProcessDeathOracle().on_event(Ctx(), dev("process_died", exit_reason="SIGNALED"))
    [translated] = ProcessDeathOracle().on_event(
        Ctx(), dev("process_died", exit_reason="SIGNALED", translated=True)
    )
    assert plain.confidence is Confidence.LIKELY
    assert translated.confidence is Confidence.POSSIBLE
    assert "telefonda doğrulayın" in translated.description
