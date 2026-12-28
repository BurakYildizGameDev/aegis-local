"""Sürekli çizen oyun yüzeyi: donma kuralının ve kurtarma öncesi ölçümün ortak sayacı (ADR 0058, 0072)."""

from __future__ import annotations

STEADY_FPS = 5.0
STEADY_SAMPLES = 4


class SteadyDrawing:
    """Art arda en az `STEADY_SAMPLES` ölçümde sürekli çizildi mi?

    Donma iki ölçümün arasına düşünce o ölçüm yalnız birkaç kare görür. Ölçüldü (koşu 52209503197): 83, 80,
    83, sonra 1 kare; sayaç sıfırlandığı için donma bildirilmedi. Çizim sürerken gelen ilk az kareli ölçüm bu
    yüzden sayacı bozmaz; ikincisi ya da sıfır kareden sonra geleni bozar (yalnız dokununca çizen oyun)."""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self._count = 0
        self._slowed = False  # sayaç dolduktan sonra az kareli bir ölçüm geldi
        self._stopped = False  # son çizimden sonra sıfır kareli ölçüm geldi

    @property
    def steady(self) -> bool:
        return self._count >= STEADY_SAMPLES

    def observe(self, frames: float, fps: float) -> None:
        if frames <= 0:
            self._stopped = True
        elif fps >= STEADY_FPS:
            self._count = 1 if self._slowed else self._count + 1
            self._slowed = self._stopped = False
        elif self.steady and not self._slowed and not self._stopped:
            self._slowed = True
        else:
            self.reset()
