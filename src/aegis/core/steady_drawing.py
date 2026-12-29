"""Sürekli çizen oyun yüzeyi: donma kuralının ve kurtarma öncesi ölçümün ortak sayacı (ADR 0058, 0072)."""

from __future__ import annotations

STEADY_FPS = 5.0
STEADY_SAMPLES = 4
SLOW_FPS = 1.0  # bunun üstü yavaş da olsa çizimdir


class SteadyDrawing:
    """Art arda en az `STEADY_SAMPLES` ölçümde sürekli çizildi mi?

    Donma iki ölçümün arasına düşünce o ölçüm yalnız birkaç kare görür. Ölçüldü (koşu 52209503197): 83, 80,
    83, sonra 1 kare; sayaç sıfırlandığı için donma bildirilmedi. Çizim sürerken gelen ilk az kareli ölçüm bu
    yüzden sayacı bozmaz; ikincisi ya da sıfır kareden sonra geleni bozar (yalnız dokununca çizen oyun).

    Yavaş makinede oyun çizerken de `STEADY_FPS` altına iner. Ölçüldü (koşu 52387486146): 75, 27, 83, 35 kare,
    sonra donma; 27'den sonra sayaç baştan başladığı için bildirilmedi. Tek yavaş ölçümden sonra oyun
    toparlanırsa ve o ölçüm saniyede en az `SLOW_FPS` kare gördüyse sayım kaldığı yerden sürer."""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self._count = 0
        self._slowed = False  # sayaç dolduktan sonra az kareli bir ölçüm geldi
        self._broken = False  # o ölçümde çizim neredeyse durmuştu
        self._stopped = False  # son çizimden sonra sıfır kareli ölçüm geldi

    @property
    def steady(self) -> bool:
        return self._count >= STEADY_SAMPLES

    def observe(self, frames: float, fps: float) -> None:
        if frames <= 0:
            self._stopped = True
        elif fps >= STEADY_FPS:
            self._count = 1 if self._broken else self._count + 1
            self._slowed = self._broken = self._stopped = False
        elif self.steady and not self._slowed and not self._stopped:
            self._slowed = True
            self._broken = fps < SLOW_FPS
        else:
            self.reset()
