"""Bellek trendi oracle'ı — TDD-1 §10 (PERF-MEM-001/002), TDD-2 §6.9.

- **PERF-MEM-001** (POSSIBLE): kayan pencerede (son `WINDOW_S`) en az `min_samples` örnek, doğrusal
  regresyon eğimi > `slope_kb_per_min` ve R² > `r2`. Tek ölçüm değil trend: GC salınımı elenir.
  Süreç yeniden başlarsa (PID değişti) örnekler sıfırlanır. Sürecin ilk `WARMUP_S` saniyesi sayılmaz ve
  pencere en az `MIN_SPAN_S` kapsamalıdır: gerçek uygulama turunda (A17) bulguların çoğu açılıştan sonraki
  ilk dakikadaki 12 örnekten geliyordu (önbellekler dolarken PSS doğal olarak artar). Artış pencerenin her
  üçte birinde, genel eğimin en az `STEADY` katıyla sürmelidir: bir kez sıçrayıp duran bellek sızıntı değildir
  (kör turlar: Word Tracer, Kakuro, AuraOrbit). Döküm kapatılmış ekranları yalnız Android'in tuttuğunu
  gösterdiyse ve artış o ekranlarla açıklanıyorsa da bulgu yoktur (Moonlight, SilentSuite). Geri yığınında
  biriken açık ekranlar için de öyledir (kör tur). Karar süreç bitince verilir (ADR 0070): artış sürecin son
  `PLATEAU_S` saniyesinde durduysa ya da sonraki süreç aynı düzeye ısınırken çıktıysa bulgu üretilmez.
- **PERF-MEM-002** (Android): kapatıldığı halde bellekte tutulan Activity'ler. Yalnızca sürücü
  ölçümden önce GC zorladıysa (`metrics.gc_forced`) bakılır: sayı o zaman yalnızca erişilebilir
  nesneleri gösterir. Görev yığınındaki kayıt sayısı (`metrics.activity_records`) düşülür: yığındaki
  Activity meşrudur, kalanı kapatılmış ama toplanmamıştır. Karar süreç başına ve süreç ömrünün sonunda
  verilir (süreç değişince ya da koşu biterken, `finalize`): son `PERSIST_SAMPLES` örneğin en düşüğü,
  sürecin en düşük değerinden en az `ACTIVITY_MIN_GROWTH` yüksekse sızıntıdır. Ara sıçramalar (gecikmeli
  mesajın bir süre tuttuğu Activity) bulgu değildir; A17 geniş turunda pencere başına "art arda artış"
  kuralı bunlardan 9 yanlış pozitif üretti (ADR 0039). Başlangıç değeri koşudaki bütün süreçlerin en
  düşüğüdür: sürecin ilk ölçümü sızıntılı ekran açıldıktan sonraya düşebilir (ölçüldü: T05, tohum 92).
  Son örnek tek başına yetmez (geçici olabilir), ama aynı pencere iki ayrı sürecin son örneğinde de sızıntı
  gösterirse yeter: sık yeniden başlayan uygulamada süreç ikinci ölçüme kadar yaşamıyor (ölçüldü: API 30).
  GC'siz ham sayıyla bulgu üretilmez (ADR 0038).
  Sürücü bellek dökümüne baktıysa (`activity_holders`, ADR 0061) son söz onundur: ekranı uygulama tutuyorsa
  bulgu CONFIRMED olur ve tutanı yazar; yalnız Android tutuyorsa ya da tutan yoksa bulgu üretilmez. Döküm
  alınamadıysa sayı tek başına POSSIBLE'dır: kör oyun turunda böyle dört uyarının ikisi yanlıştı.
Her kural koşu başına bir kez bildirilir (trend sürekli yeniden tetiklenmez).
"""

from __future__ import annotations

from collections import Counter, deque
from statistics import median
from typing import Any, ClassVar

from aegis.core.events import RunEvent
from aegis.core.findings import Confidence, FindingCandidate, FindingCategory
from aegis.core.models import Capability
from aegis.oracles.base import Oracle, OracleContext

TREND = "PERF-MEM-001"
ACTIVITY_LEAK = "PERF-MEM-002"
WINDOW_S = 600.0
WARMUP_S = 120.0
MIN_SPAN_S = 300.0
ACTIVITY_MIN_GROWTH = 2
PERSIST_SAMPLES = 2
STEADY = 0.25
PLATEAU_S = 120.0
SCREEN_KB = 4096  # Android'in tuttuğu bir ekrana yazılabilecek en çok bellek (ölçüldü: 1,0 ve 2,8 MB)
SERIES_SHOWN = 24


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
        self._grown: FindingCandidate | None = None  # bu süreçte görülen artış; karar süreç bitince
        self._growth: tuple[FindingCandidate, float] | None = None  # biten sürecin artışı, vardığı düzey (KB)
        self._pid: int | None = None
        self._started: float | None = None  # sürecin ilk örneğinin zamanı
        self._window = "?"
        self._heaps: dict[int, tuple[float, float]] = {}  # seq → (Java, yerel) yığın, KB
        self._stack: list[tuple[int, int]] = []  # (görev yığınındaki Activity, seq)
        self._retained: list[tuple[int, int]] = []  # bu süreçte (tutulan Activity, seq)
        self._floor: int | None = None  # önceki süreçlerde görülen en düşük tutulan Activity sayısı
        self._visited: set[str] = set()  # son örnekten beri görülen pencereler
        self._credit: Counter[str] = Counter()  # tutulan sayı artarken görülen pencereler
        self._seen: Counter[str] = Counter()  # pencerenin görüldüğü örnek sayısı
        self._last_seen: set[str] = set()  # bir sürecin son örneğinde sızıntı gösteren pencereler
        self._let_go: set[str] = (
            set()
        )  # bir süreçte tutulan ekranların hepsinin sonradan bırakıldığı pencereler
        self._weak: FindingCandidate | None = None  # iki sürecin son örneği: güçlüsü çıkmazsa koşu sonunda
        self._holders: dict[Any, dict[str, Any]] = {}  # süreç → son bellek dökümü
        self._reported: set[str] = set()

    def on_event(self, ctx: OracleContext, event: RunEvent) -> list[FindingCandidate]:
        if event.kind == "screen_observed":
            if event.data.get("is_target_app"):
                self._window = str(event.data.get("window_name") or "?")
                self._visited.add(self._window)
            return []
        if event.kind == "technical" and event.data.get("name") == "activity_holders":
            if "holders" in event.data:
                self._holders[event.data.get("pid")] = {**event.data, "seq": event.seq}
            return []
        if event.kind != "telemetry":
            return []
        snapshot: dict[str, Any] = event.data.get("snapshot") or {}
        if not snapshot.get("process_alive"):
            return []
        out: list[FindingCandidate] = []
        ts = float(snapshot.get("timestamp", event.ts))
        pid = snapshot.get("pid")
        if pid != self._pid:
            self._judge_trend()
            out += self._judge_process()
            self._pid = pid
            self._started = ts
            self._samples.clear()
            self._stack.clear()
            self._heaps.clear()
        metrics = snapshot.get("metrics") or {}
        if metrics.get("activity_records") is not None:
            self._stack.append((int(metrics["activity_records"]), event.seq))
        memory = snapshot.get("memory_kb")
        java, native = metrics.get("java_heap_kb"), metrics.get("native_heap_kb")
        if java is not None and native is not None:
            self._heaps[event.seq] = float(java), float(native)
        if memory is not None:
            self._trend(ctx, ts, float(memory), event.seq)
        activities = metrics.get("activities")
        if activities is not None and metrics.get("gc_forced"):
            # GC'siz sayı kapatılmış ama toplanmamış Activity'leri de sayar: bulgu üretilmez (ADR 0038).
            records = metrics.get("activity_records")
            retained = max(0, int(activities) - int(records or 0))
            windows = self._visited | {self._window}
            self._seen.update(windows)
            if self._retained and retained > self._retained[-1][0]:
                self._credit.update(windows)
            self._retained.append((retained, event.seq))
            self._visited = set()
        return out

    def finalize(self, ctx: OracleContext) -> list[FindingCandidate]:
        self._judge_trend()
        out = self._judge_process()
        if self._growth is not None:
            out.append(self._growth[0])
            self._growth = None
        if self._weak is not None and ACTIVITY_LEAK not in self._reported:
            self._reported.add(ACTIVITY_LEAK)
            out.append(self._weak)
        return out

    def _judge_trend(self) -> None:
        """Biten süreçteki artış sonuna kadar sürdü mü? Sürdüyse sonraki süreçlerle de karşılaştırılır."""
        grown, self._grown = self._grown, None
        if grown is None or self._growth is not None:
            return
        end = self._samples[-1][0]
        tail = [(t / 60.0, kb) for t, kb, _ in self._samples if end - t <= PLATEAU_S]
        if len(tail) >= 3 and linear_fit(tail)[0] <= grown.extra["steady_kb_per_min"]:
            return
        self._growth = grown, median(kb for _, kb in tail[-3:])

    def _trend(self, ctx: OracleContext, ts: float, kb: float, seq: int) -> None:
        if self._started is not None and ts - self._started < WARMUP_S:
            if self._growth is not None and kb >= self._growth[1]:
                self._growth = None  # yeni açılan süreç de bu düzeye çıkıyor: çalışma belleği
            return
        self._samples.append((ts, kb, seq))
        while self._samples and ts - self._samples[0][0] > WINDOW_S:
            self._samples.popleft()
        cfg = ctx.config.telemetry.memory_trend
        if self._grown is not None or len(self._samples) < cfg.min_samples:
            return
        if ts - self._samples[0][0] < MIN_SPAN_S:
            return
        points = [(t / 60.0, v) for t, v, _ in self._samples]
        slope, r2 = linear_fit(points)
        if slope <= cfg.slope_kb_per_min or r2 <= cfg.r2:
            return
        third = max(3, len(points) // 3)
        parts = (points[:third], points[third:-third], points[-third:])
        needed = max(cfg.slope_kb_per_min, slope * STEADY)
        if any(linear_fit(part)[0] <= needed for part in parts if len(part) >= 3):
            return  # bir kez sıçramış ya da artmış ve durmuş
        if self._android_holds() or self._open_screens():
            return
        first, last = self._samples[0], self._samples[-1]
        self._grown = FindingCandidate(
            rule_id=TREND,
            title=f"Bellek kullanımı sürekli artıyor (~{slope / 1024:.1f} MB/dk)",
            category=FindingCategory.PERFORMANCE,
            confidence=Confidence.POSSIBLE,
            fingerprint_key="memory_trend",
            description=(
                f"{len(self._samples)} örnekte ({(last[0] - first[0]) / 60:.0f} dk) PSS "
                f"{first[1] / 1024:.1f} MB → {last[1] / 1024:.1f} MB; eğim {slope:.0f} KB/dk "
                f"(eşik {cfg.slope_kb_per_min:.0f}), R²={r2:.2f}. Sürecin ilk {WARMUP_S:.0f} sn'si "
                f"(açılıştaki doğal artış) sayılmadı.{self._what_grew()}"
            ),
            related_seqs=tuple(s for _, _, s in self._samples),
            extra={
                "slope_kb_per_min": round(slope, 1),
                "r2": round(r2, 3),
                "samples": len(self._samples),
                "steady_kb_per_min": round(needed, 1),
            },
        )

    def _what_grew(self) -> str:
        """Artışın türü ve aynı sürede biriken kapatılmış ekranlar: geliştirici aramaya buradan başlar."""
        first, last = self._samples[0], self._samples[-1]
        text = ""
        if first[2] in self._heaps and last[2] in self._heaps:
            java, native = (
                f"{a / 1024:.0f} → {b / 1024:.0f} MB"
                for a, b in zip(self._heaps[first[2]], self._heaps[last[2]], strict=True)
            )
            text += f" Java belleği {java}, yerel (native) bellek {native}."
        held = [count for count, seq in self._retained if seq >= first[2]]
        if held and held[-1] - held[0] >= ACTIVITY_MIN_GROWTH:
            text += (
                f" Aynı sürede bellekte kalan kapatılmış ekran sayısı {held[0]} → {held[-1]} oldu; artış "
                "onlardan geliyor olabilir."
            )
        return text

    def _android_holds(self) -> bool:
        """Artış, yalnız Android'in tuttuğu kapatılmış ekranlardan mı geliyor? (ADR 0061)"""
        dump = self._holders.get(self._pid)
        if dump is None or dump["held_by_app"] or not dump["held_by_system"]:
            return False
        first, last = self._samples[0], self._samples[-1]
        held = [count for count, seq in self._retained if seq >= first[2]]
        screens = held[-1] - held[0] if held else 0
        return screens >= ACTIVITY_MIN_GROWTH and last[1] - first[1] <= screens * SCREEN_KB

    def _open_screens(self) -> bool:
        """Artış, geri yığınında biriken açık ekranlardan mı? Geri dönüldükçe kapanırlar (kör tur:
        araç her düğmede yeni ekran açmıştı)."""
        first, last = self._samples[0], self._samples[-1]
        stack = [count for count, seq in self._stack if seq >= first[2]]
        screens = stack[-1] - stack[0] if stack else 0
        return screens >= ACTIVITY_MIN_GROWTH and last[1] - first[1] <= screens * SCREEN_KB

    def _judge_process(self) -> list[FindingCandidate]:
        """Bitmekte olan sürecin serisi: ömrünün sonunda kalıcı olarak tutulan Activity var mı?"""
        series, credit, seen = self._retained, self._credit, self._seen
        self._retained, self._credit, self._seen, self._visited = [], Counter(), Counter(), set()
        dump = self._holders.get(self._pid)
        if not series:
            return []
        values = [c for c, _ in series]
        base = min(values) if self._floor is None else min(*values, self._floor)
        self._floor = base
        # Ana ekran her örnekte görülür, artışların hepsinde de: artışa oranı düşük olan geri düşer. Eşitlikte
        # ad belirler; küme sırası her çalıştırmada değişir ve pencere parmak izine girer.
        window = min(credit, key=lambda w: (-(credit[w] ** 2) / seen[w], w)) if credit else self._window
        peak = values.index(max(values))
        if values[peak] - base >= ACTIVITY_MIN_GROWTH and min(values[peak:]) <= base:
            self._let_go.add(window)
        if ACTIVITY_LEAK in self._reported or values[-1] - base < ACTIVITY_MIN_GROWTH:
            return []
        proven = int(dump["held_by_app"]) if dump is not None else 0
        if dump is not None and not proven:
            return []  # Android tutuyor ya da toplanmayı bekliyordu
        others = self._holders.values()
        system_only = any(d["held_by_system"] for d in others) and not any(d["held_by_app"] for d in others)
        if dump is None and system_only:
            return []  # bu sürecin dökümü yok; öncekilerde ekranları tutan yalnız Android'di
        held = min(values[-PERSIST_SAMPLES:])
        strong = len(series) > PERSIST_SAMPLES and held - base >= ACTIVITY_MIN_GROWTH
        proof = f"Son {PERSIST_SAMPLES} ölçümde en az {held}"
        if not strong and dump is not None and proven >= ACTIVITY_MIN_GROWTH:
            # (ADR 0084) Döküm uygulamanın tuttuğunu gösterdi, ekranların hepsi hiç bırakılmadı. Yığındaki
            # kayıt sayısı oynayınca sayı bir ölçümlüğüne düşebiliyor (ölçüldü: T05, tohum 82).
            after = [count for count, seq in series if seq >= dump["seq"]]
            if after and min(after) > base:
                strong, held = True, values[-1]
                proof = f"Son ölçümde {held}, bellek dökümünden beri en az {min(after)}"
        if strong:
            self._reported.add(ACTIVITY_LEAK)
        elif credit and window in self._last_seen and window not in self._let_go:
            held = values[-1]
            proof = f"Son ölçümde {held}, aynı ekran önceki bir süreçte de aynı sonucu verdi"
        else:
            if credit:
                self._last_seen.add(window)
            return []
        start = values.index(min(values))
        shown = values[start:]
        if len(shown) > SERIES_SHOWN:
            shown = shown[: SERIES_SHOWN // 2] + shown[-SERIES_SHOWN // 2 :]
            series_text = " → ".join(map(str, shown[: SERIES_SHOWN // 2])) + " → … → "
            series_text += " → ".join(map(str, shown[SERIES_SHOWN // 2 :]))
        else:
            series_text = " → ".join(map(str, shown))
        holder = next((h for h in (dump or {}).get("holders") or [] if h["by_app"]), None)
        blamed = str(holder["activity"]) if holder else window  # döküm biliyorsa tahmine gerek yok
        confirmed = holder is not None and bool((dump or {}).get("confirmed"))
        evidence = (
            f"Bellek dökümünde `{holder['activity']}` ekranını tutan: `{' → '.join(holder['path'])}`."
            + ("" if confirmed else " Yalnız bir kez bakılabildi; kısa süreli olabilir.")
            if holder
            else "Bellek dökümü alınamadığı için ekranı neyin tuttuğu doğrulanmadı."
        )
        found = FindingCandidate(
            rule_id=ACTIVITY_LEAK,
            title=(f"Activity sızıntısı olası: kapatılan {held - base} Activity bellekte kalıyor ({blamed})"),
            category=FindingCategory.PERFORMANCE,
            confidence=Confidence.CONFIRMED if confirmed else Confidence.POSSIBLE,
            fingerprint_key=f"activity_leak|{blamed}",
            description=(
                "GC'den sonra, görev yığınında olmadığı halde bellekte tutulan Activity sayısı: "
                f"{series_text}. {proof}: kapatılan Activity'ler "
                "toplanmıyor (statik referans, kaydı silinmeyen dinleyici, Handler). Sayı en çok "
                f"`{window}` ekranından sonra arttı. {evidence}"
            ),
            related_seqs=(*(s for _, s in series[start:]), *((dump["seq"],) if dump is not None else ())),
            extra={
                "retained": values[start:],
                "window": window,
                "held": held,
                "base": base,
                **({"holder": holder} if holder else {}),
            },
        )
        if not strong:
            self._weak = self._weak or found
            return []
        return [found]
