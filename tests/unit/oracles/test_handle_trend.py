"""HandleTrendOracle (PERF-HANDLE-001) ve Windows Private Bytes MemoryTrendOracle testleri."""

from __future__ import annotations

from typing import Any

from aegis.cli.commands.run import default_oracles
from aegis.core.clock import FakeClock
from aegis.core.config import RunConfig, default_config_dir
from aegis.core.events import RunEvent
from aegis.core.findings import Confidence, FindingCategory, Severity
from aegis.core.models import Action
from aegis.core.severity import load_severity_rules
from aegis.oracles.base import CanaryLookup
from aegis.oracles.handle_trend import (
    PERSIST_SAMPLES,
    RULE,
    THRESHOLDS,
    WARMUP_S,
    HandleTrendOracle,
)
from aegis.oracles.memory_trend import TREND, MemoryTrendOracle


class _Ctx:
    def __init__(self) -> None:
        self.config = RunConfig()
        self.clock = FakeClock()
        self.app_id: str | None = "AegisTargetWin"

    def recent_events(self, kinds: set[str], window_s: float) -> list[RunEvent]:
        del kinds, window_s
        return []

    def recent_actions(self, n: int) -> list[Action]:
        del n
        return []

    def canary_registry(self) -> CanaryLookup:
        raise NotImplementedError


def _telemetry(
    seq: int,
    ts: float,
    *,
    pid: int = 100,
    alive: bool = True,
    memory_kb: int | None = 50_000,
    metrics: dict[str, Any] | None = None,
) -> RunEvent:
    return RunEvent(
        seq=seq,
        ts=ts,
        kind="telemetry",
        data={
            "snapshot": {
                "timestamp": ts,
                "process_alive": alive,
                "pid": pid,
                "in_foreground": True,
                "memory_kb": memory_kb,
                "metrics": metrics if metrics is not None else {},
            }
        },
    )


def test_handle_trend_contract_registration_and_severity() -> None:
    assert HandleTrendOracle.rule_ids == (RULE,)
    # Android raporunda "kapalı oracle" notu oluşmasın diye yetenek şartı yok (ADR 0044 §2).
    assert HandleTrendOracle.required_capabilities == frozenset()
    assert PERSIST_SAMPLES == 3
    assert WARMUP_S == 10.0
    assert THRESHOLDS == {"gdi_objects": 100, "user_objects": 100, "handles": 1000}
    assert any(isinstance(oracle, HandleTrendOracle) for oracle in default_oracles())
    rules = load_severity_rules(default_config_dir() / "severity_rules.yaml")
    assert rules.severity_for(RULE) is Severity.MEDIUM


def test_step_growth_per_screen_open_emits_finding_once() -> None:
    oracle = HandleTrendOracle()
    ctx = _Ctx()

    # Açılış ısınma örneği + ısınma sonrası taban (40) + ekran açılışı başına +50 × 3 ve kalıcılık.
    points = [
        (1, 0.0, 40),
        (2, 10.0, 40),
        (3, 15.0, 90),
        (4, 20.0, 140),
        (5, 25.0, 190),
        (6, 30.0, 190),
        (7, 35.0, 240),
    ]
    emitted = []
    for seq, ts, gdi in points:
        emitted.extend(oracle.on_event(ctx, _telemetry(seq, ts, metrics={"gdi_objects": float(gdi)})))
    emitted.extend(oracle.finalize(ctx))

    assert len(emitted) == 1
    finding = emitted[0]
    assert finding.rule_id == RULE
    assert finding.category is FindingCategory.PERFORMANCE
    assert finding.confidence is Confidence.POSSIBLE
    assert finding.fingerprint_key == "PERF-HANDLE-001|gdi_objects"
    assert finding.related_seqs == (2, 3, 4, 5, 6)
    assert "40" in finding.description
    assert "190" in finding.description
    assert "+150" in finding.description
    assert "40 → 90 → 140 → 190 → 190" in finding.description


def test_user_objects_and_handles_thresholds_are_separate_per_series() -> None:
    oracle = HandleTrendOracle()
    ctx = _Ctx()

    # handles +500 eşik (1000) altında kalır → bulgu yok; user_objects +100 kalıcı → bulgu var.
    emitted = []
    samples = [
        (1, 0.0, 20, 200),
        (2, 10.0, 20, 200),
        (3, 15.0, 120, 700),
        (4, 20.0, 130, 700),
        (5, 25.0, 140, 700),
    ]
    for seq, ts, usr, handles in samples:
        emitted.extend(
            oracle.on_event(
                ctx,
                _telemetry(seq, ts, metrics={"user_objects": float(usr), "handles": float(handles)}),
            )
        )
    assert [f.fingerprint_key for f in emitted] == ["PERF-HANDLE-001|user_objects"]

    # handles tekrar tekrar artıp kalıcı olunca (en büyük basamak dışında +1000, W9b)
    # ayrı seri olarak kendi bulgusunu üretir.
    more = [
        (6, 30.0, 150, 1200),
        (7, 35.0, 160, 1250),
        (8, 40.0, 170, 1300),
        (9, 45.0, 170, 1800),
        (10, 50.0, 170, 1850),
        (11, 55.0, 170, 1900),
    ]
    for seq, ts, usr, handles in more:
        emitted.extend(
            oracle.on_event(
                ctx,
                _telemetry(seq, ts, metrics={"user_objects": float(usr), "handles": float(handles)}),
            )
        )
    emitted.extend(oracle.finalize(ctx))
    assert [f.fingerprint_key for f in emitted] == [
        "PERF-HANDLE-001|user_objects",
        "PERF-HANDLE-001|handles",
    ]


def test_growth_then_release_back_to_baseline_produces_no_finding() -> None:
    oracle = HandleTrendOracle()
    ctx = _Ctx()
    points = [
        (1, 0.0, 50),
        (2, 10.0, 50),
        (3, 15.0, 180),
        (4, 20.0, 220),
        (5, 25.0, 50),
        (6, 30.0, 50),
        (7, 35.0, 50),
    ]
    found = []
    for seq, ts, gdi in points:
        found.extend(oracle.on_event(ctx, _telemetry(seq, ts, metrics={"gdi_objects": float(gdi)})))
    found.extend(oracle.finalize(ctx))
    assert found == []


def test_warmup_growth_only_produces_no_finding() -> None:
    oracle = HandleTrendOracle()
    ctx = _Ctx()
    points = [
        (1, 0.0, 20),
        (2, 3.0, 100),
        (3, 6.0, 190),
        (4, 9.0, 260),
        (5, 10.0, 260),
        (6, 15.0, 260),
        (7, 20.0, 260),
        (8, 25.0, 260),
    ]
    found = []
    for seq, ts, gdi in points:
        found.extend(oracle.on_event(ctx, _telemetry(seq, ts, metrics={"gdi_objects": float(gdi)})))
    found.extend(oracle.finalize(ctx))
    assert found == []


def test_pid_change_resets_series_and_baseline() -> None:
    oracle = HandleTrendOracle()
    ctx = _Ctx()
    found = []
    # PID 100'de 2 yüksek örnek var ama henüz 3 kalıcı örnek yok.
    for seq, ts, gdi in [(1, 0.0, 40), (2, 10.0, 40), (3, 15.0, 180), (4, 20.0, 200)]:
        found.extend(oracle.on_event(ctx, _telemetry(seq, ts, pid=100, metrics={"gdi_objects": float(gdi)})))
    # Yeni süreç PID 200 200'den başlar ve sabit kalır: önceki PID tabanı taşınmaz → bulgu yok.
    for seq, ts, gdi in [
        (5, 25.0, 200),
        (6, 35.0, 200),
        (7, 40.0, 200),
        (8, 45.0, 200),
        (9, 50.0, 200),
    ]:
        found.extend(oracle.on_event(ctx, _telemetry(seq, ts, pid=200, metrics={"gdi_objects": float(gdi)})))
    assert found == []

    # PID 200 kendi tabanından (200) kalıcı olarak +100 artarsa bulgu üretir.
    for seq, ts, gdi in [(10, 55.0, 300), (11, 60.0, 320), (12, 65.0, 350)]:
        found.extend(oracle.on_event(ctx, _telemetry(seq, ts, pid=200, metrics={"gdi_objects": float(gdi)})))
    assert len(found) == 1
    assert found[0].extra["pid"] == 200
    assert found[0].extra["base"] == 200


def test_android_style_snapshot_and_inactive_events_produce_nothing() -> None:
    oracle = HandleTrendOracle()
    ctx = _Ctx()
    found = []
    found.extend(oracle.on_event(ctx, RunEvent(seq=1, ts=0.0, kind="screen_observed", data={})))
    found.extend(oracle.on_event(ctx, _telemetry(2, 0.0, alive=False, metrics={"gdi_objects": 500.0})))
    for i in range(6):
        found.extend(
            oracle.on_event(
                ctx,
                _telemetry(
                    3 + i,
                    float(i * 10),
                    metrics={
                        "java_heap_kb": float(10_000 + i * 500),
                        "native_heap_kb": 8_000.0,
                        "threads": 20.0,
                        "activities": float(1 + i),
                    },
                ),
            )
        )
    found.extend(oracle.finalize(ctx))
    assert found == []


def test_memory_trend_oracle_works_with_windows_private_bytes_snapshots() -> None:
    oracle = MemoryTrendOracle()
    ctx = _Ctx()
    found = []
    # İlk örnek süreci başlatır (WARMUP_S=120 sn sayılmaz).
    found.extend(
        oracle.on_event(
            ctx,
            _telemetry(
                1,
                0.0,
                pid=500,
                memory_kb=40_000,
                metrics={
                    "rss_kb": 60_000.0,
                    "threads": 12.0,
                    "processes": 1.0,
                    "handles": 350.0,
                    "gdi_objects": 50.0,
                    "user_objects": 30.0,
                },
            ),
        )
    )
    # 120..480 sn arasında 30 sn arayla +2048 KB (4096 KB/dk > varsayılan 2048 KB/dk, R²=1.0 > 0.8).
    for i in range(13):
        ts = 120.0 + i * 30.0
        private_kb = 50_000 + i * 2048
        found.extend(
            oracle.on_event(
                ctx,
                _telemetry(
                    2 + i,
                    ts,
                    pid=500,
                    memory_kb=private_kb,
                    metrics={
                        "rss_kb": float(private_kb + 15_000),
                        "threads": 12.0,
                        "processes": 1.0,
                        "handles": 350.0,
                        "gdi_objects": 50.0,
                        "user_objects": 30.0,
                    },
                ),
            )
        )
    found.extend(oracle.finalize(ctx))

    assert len(found) == 1
    assert found[0].rule_id == TREND
    assert found[0].category is FindingCategory.PERFORMANCE
    assert found[0].confidence is Confidence.POSSIBLE
    assert found[0].extra["slope_kb_per_min"] > ctx.config.telemetry.memory_trend.slope_kb_per_min
    assert found[0].extra["r2"] > ctx.config.telemetry.memory_trend.r2


def _screen(seq: int, ts: float, screen_hash: str, target: bool = True) -> RunEvent:
    return RunEvent(
        seq=seq, ts=ts, kind="screen_observed", data={"screen_hash": screen_hash, "is_target_app": target}
    )


def test_growth_while_discovering_new_screens_is_not_a_leak() -> None:
    """(W9) Yeni diyaloglar ilk açılışta nesne oluşturur (gerçek turda +531 USER); artış keşfe yazılır."""
    oracle = HandleTrendOracle()
    ctx = _Ctx()
    out = []
    seq = 0
    value = 200
    for i in range(12):
        ts = WARMUP_S + 1 + i * 5
        seq += 1
        out += oracle.on_event(ctx, _screen(seq, ts, f"s:yeni{i}"))  # her aralıkta yeni ekran
        value += 60
        seq += 1
        out += oracle.on_event(ctx, _telemetry(seq, ts + 1, metrics={"user_objects": value}))
    out += oracle.finalize(ctx)
    assert [c for c in out if c.extra.get("series") == "user_objects"] == []


def test_growth_on_revisited_screens_is_still_a_leak() -> None:
    oracle = HandleTrendOracle()
    ctx = _Ctx()
    out = []
    seq = 0
    value = 200
    for i in range(12):
        ts = WARMUP_S + 1 + i * 5
        seq += 1
        out += oracle.on_event(ctx, _screen(seq, ts, f"s:{i % 2}"))  # yalnız iki ekran arasında gidip gelme
        value += 30
        seq += 1
        out += oracle.on_event(ctx, _telemetry(seq, ts + 1, metrics={"user_objects": value}))
    out += oracle.finalize(ctx)
    found = [c for c in out if c.extra.get("series") == "user_objects"]
    assert len(found) == 1  # iki ekran ısınma süresinde keşfedildi; sonraki artışın tamamı sızıntı


def _run_threads(samples: list[tuple[int, int]]) -> list[Any]:
    """(tutamaç, iş parçacığı) serisi, 10 sn arayla; süreç sonu kararı dahil."""
    oracle, ctx = HandleTrendOracle(), _Ctx()
    out: list[Any] = []
    for i, (handles, threads) in enumerate(samples):
        event = _telemetry(i + 1, 10.0 * i, metrics={"handles": handles, "threads": threads})
        out += oracle.on_event(ctx, event)  # type: ignore[arg-type]
    return out + oracle.finalize(ctx)  # type: ignore[arg-type]


def test_thread_burst_growth_is_not_a_handle_leak() -> None:
    # Gerçek tur (muCommander): patlamadan sonra tutamaç yüksek ama sabit kalır.
    samples = [(995, 88), (957, 57), (963, 58), (2152, 314), (1487, 76), (6509, 229), (6046, 75)]
    assert _run_threads([*samples, (5971, 51), (5967, 50), (6275, 50), (6632, 65), (6689, 83)]) == []


def test_leak_after_thread_burst_is_still_reported() -> None:
    samples = [(900, 60), (900, 60), (6000, 300), (6000, 60)]
    samples += [(6000 + 500 * i, 60) for i in range(1, 7)]
    found = _run_threads(samples)
    assert [c.extra["series"] for c in found] == ["handles"]
    assert found[0].extra["base"] == 900


def test_thread_leak_that_never_subsides_is_reported_at_the_end() -> None:
    found = _run_threads(
        [(900, 60), (900, 60), (1500, 200), (2500, 400), (3500, 600), (4500, 800), (5500, 999)]
    )
    assert [c.extra["last"] for c in found] == [5500]


def test_handle_leak_with_steady_threads_is_reported() -> None:
    assert len(_run_threads([(900 + 400 * i, 60) for i in range(8)])) == 1


def test_single_step_pool_growth_is_not_a_leak() -> None:
    samples = [(2807, 60), (2139, 60), (9129, 60), (9150, 60), (9200, 60), (9180, 60), (9210, 60)]
    assert _run_threads(samples) == []


def test_new_child_processes_do_not_count_as_handle_growth() -> None:
    oracle, ctx = HandleTrendOracle(), _Ctx()
    out: list[Any] = []
    # Electron: her yeni alt süreç ~440 tutamaç getirir; sonra süreç sayısı aynıyken sızıntı başlar.
    counts = [6, 6, 8, 10, 13, 13, 13, 13]
    for i, n in enumerate(counts):
        metrics = {"handles": 440 * n, "processes": n, "threads": 60}
        out += oracle.on_event(ctx, _telemetry(i + 1, 10.0 * i, metrics=metrics))  # type: ignore[arg-type]
    assert out == []
    for i in range(6):
        metrics = {"handles": 440 * 13 + 500 * i, "processes": 13, "threads": 60}
        out += oracle.on_event(ctx, _telemetry(i + 9, 80.0 + 10 * i, metrics=metrics))  # type: ignore[arg-type]
    assert [c.extra["series"] for c in out] == ["handles"]


def test_new_child_processes_do_not_count_as_user_object_growth() -> None:
    """(W9b, Joplin) 7 → 14 süreçte 83 → 186 USER nesnesi; süreç sayısı sabitken süren artış yine bulgudur."""
    oracle, ctx = HandleTrendOracle(), _Ctx()
    out: list[Any] = []
    for i, (n, users) in enumerate([(7, 83), (7, 83), (7, 105), (11, 145), (14, 188), (14, 186), (14, 186)]):
        metrics = {"user_objects": users, "processes": n}
        out += oracle.on_event(ctx, _telemetry(i + 1, 10.0 * i, metrics=metrics))  # type: ignore[arg-type]
    assert out == []
    for i in range(6):
        metrics = {"user_objects": 186 + 40 * i, "processes": 14}
        out += oracle.on_event(ctx, _telemetry(i + 8, 70.0 + 10 * i, metrics=metrics))  # type: ignore[arg-type]
    assert [c.extra["series"] for c in out] == ["user_objects"]


def _run_gdi(samples: list[tuple[int, bool]]) -> list[Any]:
    """(GDI sayısı, bu aralıkta yeni ekran açıldı mı) örnekleri; ilk örnek ısınmadan sonraki taban."""
    oracle = HandleTrendOracle()
    ctx = _Ctx()
    out = list(oracle.on_event(ctx, _telemetry(1, 0.0, metrics={"gdi_objects": 31})))
    seq = 1
    for i, (gdi, fresh) in enumerate(samples):
        ts = WARMUP_S + 1 + i * 3
        if fresh:
            seq += 1
            out += oracle.on_event(ctx, _screen(seq, ts, f"s:yeni{i}"))
        seq += 1
        out += oracle.on_event(ctx, _telemetry(seq, ts + 1, metrics={"gdi_objects": gdi}))
    return out + oracle.finalize(ctx)


def test_leak_step_that_meets_a_new_screen_still_counts() -> None:
    """(W11) WT04, tohum 41: süreç yeniden başlayınca ekranlar yine yeni sayılıyor, üç eşit adımın ikisi
    keşfe yazılıyordu. Kalan +50 eşiğin altındaydı ve sızıntı bildirilmiyordu."""
    grown = [(131, True), (178, True), (178, False), (228, True), (228, False), (278, False)]
    out = _run_gdi([*grown, *[(278, False)] * 3])
    assert len(out) == 1
    assert out[0].extra["persisted_growth"] == 147  # son üç ölçüm 278
    assert "keşfe" not in out[0].description


def test_new_screen_growth_that_is_not_repeated_stays_excused() -> None:
    different_size = [(31, False), (131, True), (171, False), *[(211, False)] * 4]
    assert _run_gdi(different_size) == []
    only_new_screens = [(31, False), (81, True), (131, True), *[(181, True)] * 4]
    assert _run_gdi(only_new_screens) == []


def test_reported_counts_are_real_measurements() -> None:
    """(W11) Gerçek turda "-114 → 33" yazıyordu: keşif payı düşülmüş seri olduğu gibi gösteriliyordu."""
    [found] = _run_gdi([(40, False), (240, True), (265, False), (310, False), *[(350, False)] * 3])
    assert found.extra["last"] == 350
    assert found.extra["base"] == 240
    assert found.extra["persisted_growth"] == 110
