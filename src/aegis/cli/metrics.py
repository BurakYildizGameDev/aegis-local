"""Koşunun süreleri ve aracın bellek kullanımı (`run.json` → `timings`, `memory`) — TDD-2 §17, ADR 0037.

Olay günlüğüne yazılmaz: süreler her koşuda farklıdır, günlük ise aynı tohumla aynı kalmalıdır.
Sürücü çağrıları dışarıdan ölçülür; motor ve sürücü bundan habersizdir.
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from statistics import median
from typing import Any

import psutil

from aegis.core.clock import Clock
from aegis.core.events import EventReader
from aegis.core.models import Action, ActionType
from aegis.drivers.base import BaseDriver

LONG_TEXT = 256
TIMELINE_POINTS = 30
MIN_COMPARED = 5  # iki koşu karşılaştırılırken en az bu kadar ölçüm
SLOWER = 1.5
SLOWER_MIN_S = 0.1
_MB = 1024 * 1024

# (ölçüm, istatistik, üst sınır sn) — TDD-2 §17. Donanıma bağlıdır: aşmak hata değil, bilgidir.
BUDGET: tuple[tuple[str, str, float], ...] = (
    ("emulator_boot", "p50", 60),
    ("setup", "p50", 10),
    ("ui_tree", "p50", 0.4),
    ("ui_tree", "p95", 1.2),
    ("tap", "p50", 0.5),
    ("input_text", "p50", 0.6),
    ("input_text_long", "p50", 5),
    ("screenshot", "p50", 0.4),
    ("telemetry", "p50", 0.6),
    ("static_manifest", "p50", 10),
    ("static_full", "p50", 300),
    ("overhead", "p50", 90),
)
MIN_ACTIONS_PER_S = 1.0


class Metrics:
    def __init__(self, clock: Clock, proxy_pid: Callable[[], int | None] = lambda: None) -> None:
        self.clock = clock
        self.proxy_pid = proxy_pid
        self._samples: dict[str, list[float]] = {}
        self._memory: list[tuple[float, float, float]] = []  # (an, araç MB, proxy MB)

    def add(self, name: str, seconds: float) -> None:
        self._samples.setdefault(name, []).append(seconds)

    @contextmanager
    def measure(self, name: str) -> Iterator[None]:
        started = self.clock.now()
        try:
            yield
        finally:
            self.add(name, self.clock.now() - started)

    def sample_memory(self) -> None:
        proxy = self.proxy_pid()
        self._memory.append(
            (self.clock.now(), rss_mb(os.getpid()), rss_mb(proxy) if proxy is not None else 0.0)
        )

    # ------------------------------------------------------------ sürücü
    def instrument(self, driver: BaseDriver) -> None:
        """Sürücünün yavaş çağrılarını ölçülenlerle değiştirir (yalnızca bu nesnede)."""
        for method, name in (
            ("setup", "setup"),
            ("get_screen", "ui_tree"),
            ("capture_screenshot", "screenshot"),
            ("collect_telemetry", "telemetry"),
        ):
            setattr(driver, method, self._timed(getattr(driver, method), name))
        perform = driver.perform

        def timed_perform(action: Action) -> Any:
            with self.measure(action_key(action)):
                return perform(action)

        setattr(driver, "perform", timed_perform)  # noqa: B010 (mypy: yönteme atama)

    def _timed(self, call: Callable[..., Any], name: str) -> Callable[..., Any]:
        def timed(*args: Any, **kwargs: Any) -> Any:
            with self.measure(name):
                result = call(*args, **kwargs)
            if name == "telemetry":
                self.sample_memory()
            return result

        return timed

    # ------------------------------------------------------------ özet
    def summary(self, events: Path | None = None) -> dict[str, Any]:
        timings = {name: _stats(values) for name, values in sorted(self._samples.items())}
        rate = explore_rate(events) if events is not None else None
        data: dict[str, Any] = {"timings": timings}
        if rate is not None:
            data["explore_actions_per_s"] = round(rate, 2)
        data["over_budget"] = over_budget(timings, rate)
        if self._memory:
            data["memory"] = self._memory_summary()
        return data

    def _memory_summary(self) -> dict[str, Any]:
        tool = [m for _, m, _ in self._memory]
        proxy = [m for _, _, m in self._memory]
        total = [a + b for a, b in zip(tool, proxy, strict=True)]
        # Isınma (kitaplıklar, önbellekler) ilk yarıdadır; sızıntı ikinci yarıda da sürer.
        half = self._memory[len(self._memory) // 2 :]
        quarter = max(1, len(half) // 2)
        early = median(a + b for _, a, b in half[:quarter])
        late = median(a + b for _, a, b in half[-quarter:])
        hours = (half[-1][0] - half[0][0]) / 2 / 3600
        return {
            "samples": len(total),
            "tool_peak_mb": round(max(tool), 1),
            "proxy_peak_mb": round(max(proxy), 1),
            "peak_mb": round(max(total), 1),
            "end_mb": round(total[-1], 1),
            # Büyüme basamak mı sızıntı mı, süreçlerden hangisinde: [saniye, araç, proxy]
            "timeline": [
                [round(t - self._memory[0][0]), round(a, 1), round(b, 1)]
                for t, a, b in self._memory[:: max(1, len(self._memory) // TIMELINE_POINTS)]
            ],
            "late_growth_mb": round(late - early, 1),
            "late_growth_mb_per_h": round((late - early) / hours, 1) if hours > 0 else 0.0,
        }


def action_key(action: Action) -> str:
    if action.type is ActionType.INPUT_TEXT and len(action.payload or "") > LONG_TEXT:
        return "input_text_long"
    return action.type.value


def rss_mb(pid: int) -> float:
    """Sürecin bellekteki boyutu; süreç kapandıysa 0."""
    try:
        return float(psutil.Process(pid).memory_info().rss) / _MB
    except psutil.Error:
        return 0.0


def explore_rate(events: Path) -> float | None:
    """Keşif fazında saniyedeki aksiyon sayısı; faz 10 sn'den kısaysa None."""
    actions, elapsed = 0, 0.0
    began: float | None = None
    for event in EventReader(events):
        if event.kind in {"phase_changed", "run_finished"}:
            if began is not None:
                elapsed += event.ts - began
            began = event.ts if event.data.get("to") == "explore" else None
        elif event.kind == "action_performed" and began is not None:
            actions += 1
    return actions / elapsed if elapsed >= 10 else None


def over_budget(timings: dict[str, dict[str, float]], rate: float | None) -> list[str]:
    lines = [
        f"{name} {stat} {timings[name][stat]:.2f} sn (hedef {limit:g})"
        for name, stat, limit in BUDGET
        if name in timings and timings[name][stat] > limit
    ]
    if rate is not None and rate < MIN_ACTIONS_PER_S:
        lines.append(f"keşif {rate:.2f} aksiyon/sn (hedef ≥ {MIN_ACTIONS_PER_S:g})")
    return lines


def slower(before: Path, after: Path) -> list[str]:
    """İki koşunun `run.json`'ı: belirgin yavaşlayan işlemler (medyan ≥ 1,5 kat ve ≥ 0,1 sn fark)."""
    old, new = _timings(before), _timings(after)
    lines = []
    for name in sorted(old.keys() & new.keys()):
        a, b = old[name], new[name]
        if min(a["count"], b["count"]) < MIN_COMPARED:
            continue
        if b["p50"] >= a["p50"] * SLOWER and b["p50"] - a["p50"] >= SLOWER_MIN_S:
            lines.append(f"{name}: medyan {a['p50']:.2f} → {b['p50']:.2f} sn")
    return lines


def _timings(manifest: Path) -> dict[str, dict[str, float]]:
    try:
        data = json.loads(manifest.read_text(encoding="utf-8"))
        return dict(data["timings"])
    except (OSError, ValueError, KeyError, TypeError):
        return {}  # eski koşu ya da yarım manifest


def _stats(values: list[float]) -> dict[str, float]:
    ordered = sorted(values)
    p95 = ordered[min(len(ordered) - 1, int(len(ordered) * 0.95))]
    return {
        "count": len(ordered),
        "p50": round(median(ordered), 3),
        "p95": round(p95, 3),
        "max": round(ordered[-1], 3),
        "total": round(sum(ordered), 1),
    }
