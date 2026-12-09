"""Saat soyutlaması — TDD-2 §5 "Tohum (Seed) ve Saat", ADR 0004.

Motor kodu `time.time()`/`time.monotonic()` çağırmaz; `Clock` kullanır. Testlerde `FakeClock`
gerçek bekleme olmadan zamanı ilerletir, böylece aynı tohumla koşular bayt bayt aynı olur.
"""

from __future__ import annotations

import time
from typing import Protocol, runtime_checkable


@runtime_checkable
class Clock(Protocol):
    def now(self) -> float:
        """Monoton saniye (mutlak değerin anlamı yoktur; yalnızca farklar kullanılır)."""
        ...

    def sleep(self, seconds: float) -> None: ...


class SystemClock:
    """Gerçek monoton saat."""

    def now(self) -> float:
        return time.monotonic()

    def sleep(self, seconds: float) -> None:
        if seconds < 0:
            raise ValueError(f"negatif bekleme: {seconds}")
        time.sleep(seconds)


class FakeClock:
    """Elle ilerletilen saat. `sleep` beklemez, yalnızca zamanı ilerletir."""

    def __init__(self, start: float = 0.0) -> None:
        self._now = float(start)

    def now(self) -> float:
        return self._now

    def sleep(self, seconds: float) -> None:
        self.advance(seconds)

    def advance(self, seconds: float) -> None:
        if seconds < 0:
            raise ValueError(f"saat geri alınamaz: {seconds}")
        self._now += seconds
