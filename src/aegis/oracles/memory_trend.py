"""Bellek trendi oracle'ı — TDD-1 §10 (PERF-MEM-001/002), TDD-2 §6.9.

- **PERF-MEM-001** (POSSIBLE): kayan pencerede (son `WINDOW_S`) en az `min_samples` örnek, doğrusal
  regresyon eğimi > `slope_kb_per_min` ve R² > `r2`. Tek ölçüm değil trend: GC salınımı elenir.
  Süreç yeniden başlarsa (PID değişti) örnekler sıfırlanır.
- **PERF-MEM-002** (LIKELY, Android): aynı pencereye (Activity) dönüldüğü halde `Activities` nesne
  sayısı artıyor → Activity sızıntısı olası. Yalnızca sürücü ölçümden önce GC zorladıysa
  (`metrics.gc_forced`) bakılır: sayı o zaman yalnızca tutulanları gösterir. O pencerede sayı hiç
  düşmeden (eşitlik serbest) en az `ACTIVITY_MIN_GROWTH` artmışsa yeter; sızıntı olmayan ziyaretler araya
  girebilir. GC'siz ham sayı kapatılmış ama toplanmamış Activity'leri de sayar ve gerçek uygulamalarda
  yanlış pozitif üretti (ADR 0038): orada kural çalışmaz, rapor bunu sınırlama olarak yazar. Sürücü görev
  yığınındaki kayıt sayısını da verirse (`metrics.activity_records`) o düşülür: yığındaki Activity meşrudur.
Her kural koşu başına bir kez bildirilir (trend sürekli yeniden tetiklenmez).
"""

from __future__ import annotations

from collections import deque
from typing import Any, ClassVar

from aegis.core.events import RunEvent
from aegis.core.findings import Confidence, FindingCandidate, FindingCategory
from aegis.core.models import Capability
from aegis.oracles.base import Oracle, OracleContext

TREND = "PERF-MEM-001"
ACTIVITY_LEAK = "PERF-MEM-002"
WINDOW_S = 600.0
ACTIVITY_MIN_GROWTH = 2


def linear_fit(points: list[tuple[float, float]]) -> tuple[float, float]:
    """En küçük kareler: (eğim, R²). x sabitse (0, 0)."""
    n = len(points)
    mean_x = sum(x for x, _ in points) / n
    mean_y = sum(y for _, y in points) / n
    sxx = sum((x - mean_x) ** 2 for x, _ in points)
    syy = sum((y - mean_y) ** 2 for _, y in points)
    sxy = sum((x - mean_x) * (y - mean_y) for x, y in points)
    if sxx == 0:
        return 0.0, 0.0
    slope = sxy / sxx
    r2 = (sxy * sxy) / (sxx * syy) if syy > 0 else 0.0
    return slope, r2


class MemoryTrendOracle(Oracle):
    rule_ids: ClassVar[tuple[str, ...]] = (TREND, ACTIVITY_LEAK)
    required_capabilities: ClassVar[frozenset[Capability]] = frozenset({Capability.MEMORY_METRICS})

    def __init__(self) -> None:
        self._samples: deque[tuple[float, float, int]] = deque()  # (ts, kb, seq)
        self._pid: int | None = None
        self._window = "?"
        self._activities: dict[str, list[tuple[int, int]]] = {}  # pencere → [(sayı, seq)]
        self._reported: set[str] = set()

    def on_event(self, ctx: OracleContext, event: RunEvent) -> list[FindingCandidate]:
        if event.kind == "screen_observed":
            if event.data.get("is_target_app"):
                self._window = str(event.data.get("window_name") or "?")
            return []
        if event.kind != "telemetry":
            return []
        snapshot: dict[str, Any] = event.data.get("snapshot") or {}
        if not snapshot.get("process_alive"):
            return []
        pid = snapshot.get("pid")
        if pid != self._pid:
            self._pid = pid
            self._samples.clear()
            self._activities.clear()
        out: list[FindingCandidate] = []
        memory = snapshot.get("memory_kb")
        if memory is not None:
            out += self._trend(ctx, float(snapshot.get("timestamp", event.ts)), float(memory), event.seq)
        metrics = snapshot.get("metrics") or {}
        activities = metrics.get("activities")
        if activities is not None:
            records = metrics.get("activity_records")
            if records is not None:
                # Yığındaki Activity'ler meşru: X → Y → X gezintisi sayıyı sızıntı olmadan artırır (A17).
                activities = max(0, int(activities) - int(records))
            out += self._activity_leak(int(activities), event.seq, exact=bool(metrics.get("gc_forced")))
        return out

    def _trend(self, ctx: OracleContext, ts: float, kb: float, seq: int) -> list[FindingCandidate]:
        self._samples.append((ts, kb, seq))
        while self._samples and ts - self._samples[0][0] > WINDOW_S:
            self._samples.popleft()
        cfg = ctx.config.telemetry.memory_trend
        if TREND in self._reported or len(self._samples) < cfg.min_samples:
            return []
        points = [(t / 60.0, v) for t, v, _ in self._samples]
        slope, r2 = linear_fit(points)
        if slope <= cfg.slope_kb_per_min or r2 <= cfg.r2:
            return []
        self._reported.add(TREND)
        first, last = self._samples[0], self._samples[-1]
        return [
            FindingCandidate(
                rule_id=TREND,
                title=f"Bellek kullanımı sürekli artıyor (~{slope / 1024:.1f} MB/dk)",
                category=FindingCategory.PERFORMANCE,
                confidence=Confidence.POSSIBLE,
                fingerprint_key="memory_trend",
                description=(
                    f"{len(self._samples)} örnekte PSS {first[1] / 1024:.1f} MB → {last[1] / 1024:.1f} MB; "
                    f"eğim {slope:.0f} KB/dk (eşik {cfg.slope_kb_per_min:.0f}), R²={r2:.2f}."
                ),
                related_seqs=tuple(s for _, _, s in self._samples),
                extra={
                    "slope_kb_per_min": round(slope, 1),
                    "r2": round(r2, 3),
                    "samples": len(self._samples),
                },
            )
        ]

    def _activity_leak(self, count: int, seq: int, exact: bool = False) -> list[FindingCandidate]:
        history = self._activities.setdefault(self._window, [])
        if exact and history and count < history[-1][0]:
            history.clear()  # GC sonrası düşüş: tutulan yok, seri yeniden başlar
        history.append((count, seq))
        if ACTIVITY_LEAK in self._reported:
            return []
        if not exact:
            # GC'siz sayı, kapatılmış ama toplanmamış Activity'leri de içerir. Gerçek uygulama turunda
            # (A17) döndürme ve geri gezinme 10 uygulamanın 7'sinde art arda artış üretti, hiçbiri
            # sızıntı değildi: GC zorlanamıyorsa bulgu üretilmez, rapor sınırlama yazar (ADR 0038).
            return []
        recent = history  # düşmeyen seri (eşitlik serbest)
        if len(recent) < 2:
            return []
        values = [c for c, _ in recent]
        if values[-1] - values[0] < ACTIVITY_MIN_GROWTH:
            return []
        self._reported.add(ACTIVITY_LEAK)
        return [
            FindingCandidate(
                rule_id=ACTIVITY_LEAK,
                title=f"Activity sızıntısı olası: {self._window} ekranına dönüldükçe Activity sayısı artıyor",
                category=FindingCategory.PERFORMANCE,
                confidence=Confidence.LIKELY,
                fingerprint_key=f"activity_leak|{self._window}",
                description=(
                    "Aynı pencerede ardışık örneklerde (GC sonrası, görev yığınındakiler düşülerek) bellekte "
                    "tutulan Activity sayısı: "
                    f"{' → '.join(map(str, values))}. "
                    "Kapatılan Activity'ler toplanmıyor (statik referans, dinleyici, Handler)."
                ),
                related_seqs=tuple(s for _, s in recent),
                extra={"activities": values, "window": self._window},
            )
        ]
