"""Windows tutamaç, GDI ve USER nesne sızıntısı oracle'ı — ADR 0044 §2 (PERF-HANDLE-001).

Yetenek şartı yoktur: serileri yalnızca `HANDLE_METRICS` bildiren sürücü (Windows) üretir; Android anlık
görüntülerinde bu seriler bulunmadığından oracle sessiz kalır ve raporda "kapalı oracle" notu oluşmaz
(`DeepLinkRedirectOracle`'ın Windows'taki durumu gibi). Seri başına (`gdi_objects`,
`user_objects`, `handles`) ve süreç başına (`pid` değişince sıfırlanır) çalışır:

- Sürecin ilk `WARMUP_S` saniyesi taban sayılmaz (pencere açılırken nesneler doğal olarak artar).
- Karar `PERF-MEM-002`'deki gibi kalıcılığa bakar, tek sıçramaya değil: son `PERSIST_SAMPLES`
  örneğin en düşüğü, sürecin o seriye ait en düşük değerinden en az eşik kadar yüksekse sızıntıdır.
- Eşikler: GDI ≥ 100, USER ≥ 100, çekirdek tutamacı ≥ 1000.
- (W9) Keşif payı: iki örnek arasında hedefte ilk kez görülen bir ekran açıldıysa o aralıktaki artış keşfe
  yazılır ve seriden düşülür. Masaüstü uygulamaları diyalogları ilk açılışta oluşturup gizli tutar (gerçek
  turda yeni diyaloglarla +500 USER nesnesi); sızıntı, yeni ekran açılmadan da süren artıştır.
- (W11) Aynı büyüklükte en az `REPEATS` artış varsa ve bunların en az biri yeni ekran açılmadan geldiyse
  keşfe yazılanlar sızıntının adımıdır ve geri eklenir. Ölçüldü: WT04 her açılışta +50 sızdırıyor; süreç
  yeniden başlayınca ekranlar yine "yeni" sayıldığından üç adımın ikisi düşülüyor, sızıntı kaçıyordu.
- (W11) Bulguda gösterilen sayılar gerçek ölçüme göre kaydırılır: keşif payı düşülmüş seri eksiye inebilir.
- (W9b, ADR 0048 §10) İş parçacığı patlaması: iş parçacığı sayısı sürecin en düşük değerinin
  `THREAD_BURST` üstündeyken artan çekirdek tutamacı seriden düşülür. JVM biten iş parçacıklarının
  tutamaçlarını yeniden kullanmak için saklar (gerçek turda 60 → 314 iş parçacığı, 963 → 6000 tutamaç, sonra
  sabit). Patlama sürerken karar verilmez; süreç sonunda hâlâ sürüyorsa bu bir iş parçacığı sızıntısı
  olabilir, ham seriye bakılır.
- (W9b, ADR 0048 §10) Çekirdek tutamacında tekrar aranır: en büyük tek aralık artışı kalıcı artıştan düşülür,
  kalan eşiği geçmelidir. Bir kez büyüyüp sabit kalan havuz sızıntı değildir.
- (W9b) Bütün seriler süreç ailesinin toplamıdır; taban, son ölçümlerden az süreçli örneklerden alınmaz (yeni
  alt süreç kendi tutamaç ve nesneleriyle gelir).
- Seri başına koşu başına en fazla bir bulgu üretilir; karar hem her telemetri olayında hem de
  süreç değişiminde / `finalize` aşamasında verilir.
"""

from __future__ import annotations

from itertools import pairwise
from typing import Any, ClassVar

from aegis.core.events import RunEvent
from aegis.core.findings import Confidence, FindingCandidate, FindingCategory
from aegis.oracles.base import Oracle, OracleContext

RULE = "PERF-HANDLE-001"
PERSIST_SAMPLES = 3
WARMUP_S = 10.0
SERIES_SHOWN = 24
THREAD_BURST = 100
REPEATS = 3
REPEAT_MIN = 20  # daha küçük artışlar olağan dalgalanmadır
REPEAT_TOLERANCE = 0.1
THRESHOLDS: dict[str, int] = {
    "gdi_objects": 100,
    "user_objects": 100,
    "handles": 1000,
}
_SERIES_LABELS: dict[str, str] = {
    "gdi_objects": "GDI nesnesi",
    "user_objects": "USER nesnesi",
    "handles": "Çekirdek tutamacı",
}


class HandleTrendOracle(Oracle):
    rule_ids: ClassVar[tuple[str, ...]] = (RULE,)

    def __init__(self) -> None:
        self._pid: int | None = None
        self._started: float | None = None
        self._series: dict[str, list[tuple[int, int]]] = {name: [] for name in THRESHOLDS}
        self._reported: set[str] = set()
        self._screens: set[str] = set()
        self._discovered = False  # son örnekten beri hedefte yeni ekran açıldı mı
        self._last_raw: dict[str, int] = {}
        self._discovery_growth: dict[str, int] = dict.fromkeys(THRESHOLDS, 0)
        # Adımlar: keşfe yazılan artışlar (örnek sırası, artış) ve yeni ekran açılmadan görülen artışlar.
        self._excused: dict[str, list[tuple[int, int]]] = {name: [] for name in THRESHOLDS}
        self._plain_steps: dict[str, list[int]] = {name: [] for name in THRESHOLDS}
        self._threads_min: int | None = None
        self._burst_samples = 0  # art arda kaç örnektir iş parçacığı patlaması sürüyor
        self._burst_growth = 0
        self._burst_offsets: list[int] = []  # `handles` serisiyle aynı uzunlukta: düşülen patlama payı
        # Serilerle aynı uzunlukta: her örnekteki süreç sayısı
        self._process_counts: dict[str, list[int]] = {name: [] for name in THRESHOLDS}

    def on_event(self, ctx: OracleContext, event: RunEvent) -> list[FindingCandidate]:
        del ctx
        if event.kind == "screen_observed":
            screen_hash = event.data.get("screen_hash")
            if event.data.get("is_target_app") and screen_hash and screen_hash not in self._screens:
                self._screens.add(str(screen_hash))
                self._discovered = True
            return []
        if event.kind != "telemetry":
            return []
        snapshot: dict[str, Any] = event.data.get("snapshot") or {}
        if not snapshot.get("process_alive"):
            return []
        out: list[FindingCandidate] = []
        raw_ts = snapshot.get("timestamp")
        ts = float(event.ts if raw_ts is None else raw_ts)
        raw_pid = snapshot.get("pid")
        pid = int(raw_pid) if raw_pid is not None else None
        if self._started is None or pid != self._pid:
            if self._started is not None:
                out += self._judge_process(clear=True)
            self._pid = pid
            self._started = ts
            self._reset_series()
        if ts - self._started < WARMUP_S:
            return out
        metrics: dict[str, Any] = snapshot.get("metrics") or {}
        in_burst = self._track_threads(metrics.get("threads"))
        for series_name in THRESHOLDS:
            raw = metrics.get(series_name)
            if raw is None:
                continue
            value = round(float(raw))
            previous = self._last_raw.get(series_name)
            if previous is not None and self._discovered and value > previous:
                self._discovery_growth[series_name] += value - previous
                self._excused[series_name].append((len(self._series[series_name]), value - previous))
            elif previous is not None and series_name == "handles":
                if value < previous:  # bırakılan tutamaç önce patlama payından düşer
                    self._burst_growth = max(0, self._burst_growth - (previous - value))
                elif in_burst:
                    self._burst_growth += value - previous
            if previous is not None and not self._discovered and value - previous >= REPEAT_MIN:
                self._plain_steps[series_name].append(value - previous)
            if series_name == "handles":
                self._burst_offsets.append(self._burst_growth)
            self._process_counts[series_name].append(round(float(metrics.get("processes") or 1)))
            self._last_raw[series_name] = value
            self._series[series_name].append((value - self._discovery_growth[series_name], event.seq))
        self._discovered = False
        out += self._judge_process(clear=False)
        return out

    def finalize(self, ctx: OracleContext) -> list[FindingCandidate]:
        del ctx
        return self._judge_process(clear=True)

    def _track_threads(self, raw: Any) -> bool:
        """Son örnek aralığı iş parçacığı patlamasına değiyor mu? (aralığın başında ya da sonunda)"""
        if raw is None:
            return False
        threads = round(float(raw))
        self._threads_min = threads if self._threads_min is None else min(self._threads_min, threads)
        was_burst = self._burst_samples > 0
        elevated = threads - self._threads_min >= THREAD_BURST
        self._burst_samples = self._burst_samples + 1 if elevated else 0
        return elevated or was_burst

    def _returned(self, series_name: str) -> list[tuple[int, int]]:
        """Keşfe yazılmış ama yeni ekran açılmadan da aynı büyüklükte yinelenen artışlar."""
        excused = [item for item in self._excused[series_name] if item[1] >= REPEAT_MIN]
        plain = self._plain_steps[series_name]

        def alike(steps: list[int], growth: int) -> int:
            return sum(abs(step - growth) <= REPEAT_TOLERANCE * growth for step in steps)

        sizes = [growth for _, growth in excused]
        return [
            (start, growth)
            for start, growth in excused
            if (seen := alike(plain, growth)) and seen + alike(sizes, growth) >= REPEATS
        ]

    def _judged_samples(self, series_name: str, *, clear: bool) -> list[tuple[int, int]]:
        samples = self._series[series_name]
        if series_name != "handles":
            returned = self._returned(series_name)
            return [
                (value + sum(growth for start, growth in returned if index >= start), seq)
                for index, (value, seq) in enumerate(samples)
            ]
        if self._burst_samples:
            if not clear:
                return []
            if self._burst_samples >= PERSIST_SAMPLES:
                return samples
        return [
            (value - offset, seq) for (value, seq), offset in zip(samples, self._burst_offsets, strict=True)
        ]

    def _reset_series(self) -> None:
        self._threads_min = None
        self._burst_samples = 0
        self._burst_growth = 0
        self._burst_offsets = []
        self._process_counts = {name: [] for name in THRESHOLDS}
        self._series = {name: [] for name in THRESHOLDS}
        self._last_raw = {}
        self._discovery_growth = dict.fromkeys(THRESHOLDS, 0)
        self._excused = {name: [] for name in THRESHOLDS}
        self._plain_steps = {name: [] for name in THRESHOLDS}
        # Yeni süreç diyaloglarını yeniden oluşturur: ekranlar süreç başına ilk kez görülmüş sayılır.
        self._screens = set()

    def _judge_process(self, *, clear: bool) -> list[FindingCandidate]:
        out: list[FindingCandidate] = []
        for series_name, threshold in THRESHOLDS.items():
            samples = self._judged_samples(series_name, clear=clear)
            if series_name in self._reported or len(samples) < PERSIST_SAMPLES + 1:
                continue
            step = 0
            counts = self._process_counts[series_name]
            processes = min(counts[-PERSIST_SAMPLES:])
            samples = [s for s, n in zip(samples, counts, strict=True) if n >= processes]
            if len(samples) < PERSIST_SAMPLES + 1:
                continue
            values = [v for v, _ in samples]
            base = min(values)
            held = min(values[-PERSIST_SAMPLES:])
            if series_name == "handles":
                since = values[values.index(base) :]
                step = max((b - a for a, b in pairwise(since)), default=0)
            if held - base - max(step, 0) < threshold:
                continue
            self._reported.add(series_name)
            out.append(self._build_candidate(series_name, samples, base, held, threshold))
        if clear:
            self._reset_series()
        return out

    def _build_candidate(
        self,
        series_name: str,
        samples: list[tuple[int, int]],
        base: int,
        held: int,
        threshold: int,
    ) -> FindingCandidate:
        excused = self._discovery_growth[series_name]
        if series_name != "handles":
            excused -= sum(step for _, step in self._returned(series_name))
            samples = [(value + excused, seq) for value, seq in samples]
            base, held = base + excused, held + excused
        values = [v for v, _ in samples]
        last = values[-1]
        growth = last - base
        persisted = held - base
        start = values.index(base)
        shown = values[start:]
        if len(shown) > SERIES_SHOWN:
            half = SERIES_SHOWN // 2
            series_text = " → ".join(map(str, shown[:half])) + " → … → "
            series_text += " → ".join(map(str, shown[-half:]))
        else:
            series_text = " → ".join(map(str, shown))
        label = _SERIES_LABELS[series_name]
        return FindingCandidate(
            rule_id=RULE,
            title=f"{label} sızıntısı olası: {base} → {last} (+{growth})",
            category=FindingCategory.PERFORMANCE,
            confidence=Confidence.POSSIBLE,
            fingerprint_key=f"{RULE}|{series_name}",
            description=(
                f"`{series_name}` ({label}) sayısı taban {base} değerinden son ölçümde {last} değerine "
                f"çıktı (artış +{growth}, son {PERSIST_SAMPLES} ölçümde en az {held} / kalıcı artış "
                f"+{persisted}, eşik {threshold}). Sürecin ilk {WARMUP_S:.0f} sn'si taban sayılmadı"
                + (
                    f"; yeni ekran açılan aralıklardaki +{excused} artış keşfe yazılıp düşüldü"
                    if excused
                    else ""
                )
                + f". Örnekler: {series_text}."
            ),
            related_seqs=tuple(seq for _, seq in samples[start:]),
            extra={
                "series": series_name,
                "base": base,
                "last": last,
                "held": held,
                "growth": growth,
                "persisted_growth": persisted,
                "threshold": threshold,
                "pid": self._pid,
                "values": values[start:],
            },
        )
