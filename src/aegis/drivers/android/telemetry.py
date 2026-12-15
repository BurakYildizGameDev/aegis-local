"""Bellek ve CPU telemetrisi — TDD-2 §6.9.

Saf ayrıştırıcılar (`parse_meminfo`, `parse_proc_stat`) ve iki ölçüm arasındaki CPU yüzdesini
hesaplayan `CpuSampler`. CPU iki biçimde raporlanır:

- `cpu_percent`: süreç toplamı, çekirdek sayısına normalize (TDD-2 §6.9; 4 çekirdekte tam dolu tek
  thread = %25).
- `metrics["main_thread_cpu_percent"]`: ana thread (`/proc/<pid>/task/<pid>/stat`), tek çekirdeğe
  göre. Ana thread'i kilitleyen meşgul döngü burada ~%100 görünür (PERF-CPU-001).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

CLK_TCK = 100  # Android çekirdeklerinde USER_HZ sabit 100

_PSS_TOTAL = re.compile(r"TOTAL PSS:\s+(\d+)")
_TOTAL_ROW = re.compile(r"^\s*TOTAL\s+(\d+)", re.MULTILINE)
_RSS_TOTAL = re.compile(r"TOTAL RSS:\s+(\d+)")
_JAVA = re.compile(r"Java Heap:\s+(\d+)")
_NATIVE = re.compile(r"^\s*Native Heap:\s+(\d+)", re.MULTILINE)
_ACTIVITIES = re.compile(r"Activities:\s+(\d+)")
_VIEWS = re.compile(r"\bViews:\s+(\d+)")
_APP_CONTEXTS = re.compile(r"AppContexts:\s+(\d+)")
_WEBVIEWS = re.compile(r"WebViews:\s+(\d+)")
_PID = re.compile(r"\*\* MEMINFO in pid (\d+)")


@dataclass(frozen=True)
class MemInfo:
    pid: int | None
    total_pss_kb: int
    total_rss_kb: int | None = None
    java_heap_kb: int | None = None
    native_heap_kb: int | None = None
    activities: int | None = None
    views: int | None = None
    app_contexts: int | None = None
    webviews: int | None = None

    def metrics(self) -> dict[str, float]:
        values = {
            "total_pss_kb": self.total_pss_kb,
            "total_rss_kb": self.total_rss_kb,
            "java_heap_kb": self.java_heap_kb,
            "native_heap_kb": self.native_heap_kb,
            "activities": self.activities,
            "views": self.views,
            "app_contexts": self.app_contexts,
            "webviews": self.webviews,
        }
        return {k: float(v) for k, v in values.items() if v is not None}


def _first(pattern: re.Pattern[str], text: str) -> int | None:
    match = pattern.search(text)
    return int(match.group(1)) if match else None


def parse_meminfo(text: str) -> MemInfo | None:
    """`dumpsys meminfo <pkg>`. Süreç yoksa ("No process found") None.

    PSS: `TOTAL PSS:` satırı; eski sürümlerde yoksa tablodaki `TOTAL` satırının ilk sütunu.
    """
    total = _first(_PSS_TOTAL, text)
    if total is None:
        total = _first(_TOTAL_ROW, text)
    if total is None:
        return None
    app_summary = text.split("App Summary", 1)[1] if "App Summary" in text else ""
    return MemInfo(
        pid=_first(_PID, text),
        total_pss_kb=total,
        total_rss_kb=_first(_RSS_TOTAL, text),
        java_heap_kb=_first(_JAVA, app_summary),
        native_heap_kb=_first(_NATIVE, app_summary),
        activities=_first(_ACTIVITIES, text),
        views=_first(_VIEWS, text),
        app_contexts=_first(_APP_CONTEXTS, text),
        webviews=_first(_WEBVIEWS, text),
    )


@dataclass(frozen=True)
class ProcStat:
    pid: int
    comm: str
    state: str
    utime: int  # tick
    stime: int
    threads: int
    starttime: int

    @property
    def ticks(self) -> int:
        return self.utime + self.stime


_HIST = re.compile(r"Hist\s+#\d+: ActivityRecord\{\S+ u\d+ ([\w.]+)/")


def parse_activity_records(text: str, package: str) -> int | None:
    """`dumpsys activity activities`: paketin görev yığınlarındaki Activity kaydı sayısı (ADR 0038).

    Canlı Activity nesnesi (meminfo) − yığındaki kayıt = hiçbir yerde gösterilmediği halde bellekte
    tutulan Activity. Çıktıda hiç `Hist #` satırı yoksa biçim tanınmadı: None."""
    rows = _HIST.findall(text)
    if not rows:
        return None
    return sum(1 for owner in rows if owner == package)


def parse_proc_stat(text: str) -> ProcStat | None:
    """`/proc/<pid>/stat`. `comm` boşluk ve parantez içerebilir: son `)` sınır alınır."""
    line = text.strip().splitlines()[0] if text.strip() else ""
    open_paren, close_paren = line.find("("), line.rfind(")")
    if open_paren < 0 or close_paren < open_paren:
        return None
    try:
        pid = int(line[:open_paren].strip())
        rest = line[close_paren + 1 :].split()
        # rest[0] = alan 3 (state); utime=14, stime=15, num_threads=20, starttime=22 (1 tabanlı)
        return ProcStat(
            pid=pid,
            comm=line[open_paren + 1 : close_paren],
            state=rest[0],
            utime=int(rest[11]),
            stime=int(rest[12]),
            threads=int(rest[17]),
            starttime=int(rest[19]),
        )
    except (ValueError, IndexError):
        return None


class CpuSampler:
    """Ardışık `/proc` ölçümlerinden CPU yüzdesi. PID değişirse (yeniden başlatma) sıfırlanır."""

    def __init__(self, cores: int = 1, clk_tck: int = CLK_TCK) -> None:
        self.cores = max(1, cores)
        self.clk_tck = clk_tck
        self._last: tuple[int, int, int, float] | None = None  # pid, starttime, ticks, t

    def sample(self, stat: ProcStat, now_s: float) -> float | None:
        """Tek çekirdeğe göre yüzde (100 = bir çekirdek tam dolu). İlk ölçümde None."""
        last = self._last
        self._last = (stat.pid, stat.starttime, stat.ticks, now_s)
        if last is None or last[0] != stat.pid or last[1] != stat.starttime:
            return None
        elapsed = now_s - last[3]
        if elapsed <= 0:
            return None
        return max(0.0, (stat.ticks - last[2]) / (elapsed * self.clk_tck) * 100.0)

    def normalized(self, core_percent: float | None) -> float | None:
        return None if core_percent is None else core_percent / self.cores

    def reset(self) -> None:
        self._last = None


def parse_epoch_ns(text: str) -> float | None:
    """`date +%s%N` → saniye. `%N` desteklenmiyorsa (`1733672712N`) saniye hassasiyeti."""
    token = text.strip().splitlines()[0].strip() if text.strip() else ""
    if token.isdigit():
        return int(token) / 1e9 if len(token) > 12 else float(token)
    if token.endswith("N") and token[:-1].isdigit():
        return float(token[:-1])
    return None


def median(values: list[float]) -> float:
    ordered = sorted(values)
    mid = len(ordered) // 2
    return ordered[mid] if len(ordered) % 2 else (ordered[mid - 1] + ordered[mid]) / 2
