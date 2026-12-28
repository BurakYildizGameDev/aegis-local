"""Donan oyunu yeniden başlatmadan önce doğrulama — Faz 22b, ADR 0058.

Oyun donunca dokunuşlar da etkisiz kalır ve takılma kurtarması uygulamayı yeniden başlatır. Ölçüldü (koşu
51650502367): bu, `UX-FREEZE-001`'in istediği üç ölçümden önce oluyor ve donma hiç bildirilmiyordu.
Kurtarmadan önce kareler birkaç kez daha ölçülür; yalnız sürekli çizdiği görülmüş ekranda. Donması doğrulanan
pencere yeniden ölçülmez.
"""

from __future__ import annotations

from aegis.core.models import TelemetrySnapshot
from aegis.core.steady_drawing import SteadyDrawing

PROBE_ZEROS = 3
PROBE_SAMPLES = 5
PROBE_WAIT_S = 5.1  # üç sıfır ölçüm en az 10 sn'ye yayılsın


class FreezeProbe:
    def __init__(self) -> None:
        self._drawing = SteadyDrawing()
        self._pid: int | None = None
        self._confirmed: set[str] = set()

    def observe(self, snapshot: TelemetrySnapshot) -> int | None:
        """Ölçümü kaydeder, yeni kare sayısını döndürür (None: ölçülemedi ya da süreç değişti)."""
        frames = snapshot.metrics.get("surface_new_frames")
        if snapshot.pid != self._pid or frames is None or not snapshot.in_foreground:
            self._pid = snapshot.pid
            self._drawing.reset()
            return None
        self._drawing.observe(frames, snapshot.metrics.get("surface_fps", 0.0))
        return int(frames)

    def wanted(self, window: str) -> bool:
        return self._drawing.steady and window not in self._confirmed

    def confirm(self, window: str) -> None:
        self._confirmed.add(window)
