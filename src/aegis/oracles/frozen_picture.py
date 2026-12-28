"""Donmuş oyun görüntüsü oracle'ı — Faz 22b, ADR 0058 (UX-FREEZE-001).

Sürekli çizen oyunun (menüde bile saniyede en az `STEADY_FPS` kare) yüzeyi hiç yeni kare üretmemeye başlarsa
görüntü donmuştur. Yalnız dokununca çizen oyunda (ölçüldü: Unciv) sıfır kare olağandır; bu yüzden önce
`STEADY_SAMPLES` ardışık örnekte sürekli çizdiği görülmüş olmalı (`core.steady_drawing`).
Aynı anda çökme ya da ANR varsa donma onun belirtisidir.
"""

from __future__ import annotations

from typing import Any, ClassVar

from aegis.core.events import RunEvent
from aegis.core.findings import Confidence, FindingCandidate, FindingCategory
from aegis.core.steady_drawing import SteadyDrawing
from aegis.oracles.base import Oracle, OracleContext

RULE = "UX-FREEZE-001"
FROZEN_SAMPLES = 3
FROZEN_S = 10.0
CAUSE_WINDOW_S = 30.0
_CAUSES = frozenset({"anr", "crash_managed", "crash_native", "process_died", "oom_kill"})


class FrozenPictureOracle(Oracle):
    rule_ids: ClassVar[tuple[str, ...]] = (RULE,)

    def __init__(self) -> None:
        self._window: str | None = None
        self._pid: Any = None
        self._drawing = SteadyDrawing()
        self._zeros: list[tuple[float, int]] = []
        self._reported: set[str] = set()

    def on_event(self, ctx: OracleContext, event: RunEvent) -> list[FindingCandidate]:
        if event.kind == "screen_observed":
            window = str(event.data.get("window_name") or "")
            if window != self._window or event.data.get("tree_available") is not False:
                self._reset()  # üstüne diyalog geldi ya da başka ekrana geçildi: oyun durmuş olabilir
            self._window = window
            return []
        if event.kind != "telemetry":
            return []
        snapshot: dict[str, Any] = event.data.get("snapshot") or {}
        metrics: dict[str, Any] = snapshot.get("metrics") or {}
        frames, pid = metrics.get("surface_new_frames"), snapshot.get("pid")
        if frames is None or not snapshot.get("in_foreground") or pid != self._pid:
            self._reset()
            self._pid = pid
            return []
        self._drawing.observe(frames, float(metrics.get("surface_fps") or 0.0))
        if frames > 0:
            self._zeros = []
            return []
        if not self._drawing.steady:
            self._drawing.reset()
            return []
        self._zeros.append((event.ts, event.seq))
        seconds = event.ts - self._zeros[0][0]
        if len(self._zeros) < FROZEN_SAMPLES or seconds < FROZEN_S or self._window in self._reported:
            return []
        recent = ctx.recent_events({"device_event"}, CAUSE_WINDOW_S)
        if any((e.data.get("event") or {}).get("type") in _CAUSES for e in recent):
            return []
        window = self._window or "?"
        self._reported.add(window)
        return [
            FindingCandidate(
                rule_id=RULE,
                title=f"Oyun görüntüsü dondu ({window})",
                category=FindingCategory.STABILITY,
                confidence=Confidence.POSSIBLE,
                fingerprint_key=f"freeze|{window}",
                description=(
                    f"Sürekli çizen ekran {seconds:.0f} sn boyunca ({len(self._zeros)} ardışık ölçüm) "
                    "hiç yeni kare üretmedi. Uygulama çalışıyor ve ön planda; sistem ANR bildirmedi."
                ),
                related_seqs=tuple(seq for _, seq in self._zeros),
                evidence_requests=("screenshot_now",),
                extra={"window_name": window, "seconds": round(seconds, 1)},
            )
        ]

    def _reset(self) -> None:
        self._drawing.reset()
        self._zeros = []
