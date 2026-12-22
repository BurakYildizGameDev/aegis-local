"""CPU kilitlenmesi oracle'ı — TDD-1 §10 (PERF-CPU-001).

`CPU > %90` ve UI 3 ardışık örnekte değişmiyor → LIKELY. CPU değeri olarak varsa ana thread'in tek
çekirdeğe göre yüzdesi (`metrics["main_thread_cpu_percent"]`) kullanılır: UI'ı kilitleyen meşgul döngü
çok çekirdekli cihazda süreç toplamında (çekirdeğe normalize) %25'te kalabilir.

(W9b) Windows'ta bu ölçü pencerenin sahibi olan UI iş parçacığıdır; önceden süreç toplamı kullanılıyordu ve
JVM'in GC/JIT iş parçacıkları "UI kilitlenmesi" sayılabiliyordu. Swing'de pencereleri AWT iş parçacığı
sahiplenir; EDT'deki meşgul döngü bu ölçüye girmez.
"""

from __future__ import annotations

from typing import Any, ClassVar

from aegis.core.events import RunEvent
from aegis.core.findings import Confidence, FindingCandidate, FindingCategory
from aegis.core.models import Capability
from aegis.oracles.base import Oracle, OracleContext

RULE = "PERF-CPU-001"
CPU_THRESHOLD = 90.0
CONSECUTIVE = 3


class CpuHangOracle(Oracle):
    rule_ids: ClassVar[tuple[str, ...]] = (RULE,)
    required_capabilities: ClassVar[frozenset[Capability]] = frozenset({Capability.CPU_METRICS})

    def __init__(self) -> None:
        self._screen: str | None = None
        self._window = "?"
        self._streak: list[tuple[str | None, float, int]] = []  # (ekran, cpu, seq)
        self._reported: set[str] = set()

    def on_event(self, ctx: OracleContext, event: RunEvent) -> list[FindingCandidate]:
        if event.kind == "screen_observed":
            self._screen = str(event.data.get("screen_hash"))
            self._window = str(event.data.get("window_name") or "?")
            return []
        if event.kind != "telemetry":
            return []
        snapshot: dict[str, Any] = event.data.get("snapshot") or {}
        metrics: dict[str, Any] = snapshot.get("metrics") or {}
        cpu = metrics.get("main_thread_cpu_percent", snapshot.get("cpu_percent"))
        if cpu is None or float(cpu) <= CPU_THRESHOLD or not snapshot.get("process_alive"):
            self._streak = []
            return []
        if self._streak and self._streak[-1][0] != self._screen:
            self._streak = []  # UI değişti: kilit yok
        self._streak.append((self._screen, float(cpu), event.seq))
        key = f"cpu_hang|{self._window}"
        if len(self._streak) < CONSECUTIVE or key in self._reported:
            return []
        self._reported.add(key)
        values = [round(c) for _, c, _ in self._streak]
        return [
            FindingCandidate(
                rule_id=RULE,
                title=f"UI kilitlenmesi: {self._window} ekranında CPU sürekli yüksek",
                category=FindingCategory.PERFORMANCE,
                confidence=Confidence.LIKELY,
                fingerprint_key=key,
                description=(
                    f"{len(self._streak)} ardışık örnekte CPU %{', %'.join(map(str, values))} "
                    "ve ekran değişmedi."
                ),
                related_seqs=tuple(s for _, _, s in self._streak),
                evidence_requests=("screenshot_now", "ui_tree_now"),
                extra={"cpu_percent": values},
            )
        ]
