"""Minimizasyon (delta debugging) — TDD-1 §17.2, ADR 0024.

Repro zincirini, bulgu hâlâ üretilirken küçültür. Her deneme gerçek bir replay'dir (pahalı): deneme sayısı
(`max_attempts`, varsayılan 30) ve süre (`time_budget_s`) bütçeyle sınırlıdır. Bütçe biterse o ana kadarki
en küçük çalışan zincir döner (`complete=False`).

1. Önce tam zincir denenir: üretilemiyorsa minimizasyon yapılmaz.
2. Adaylar (`hints`, küçükten büyüğe): replay modülü ekran geçişlerinden "başlangıçtan o ekrana en kısa
   kayıtlı yol + son ekran girişinden sonrası" adayları üretir. İlk çalışan aday ddmin'in girdisi olur.
3. Aday yoksa ya da hiçbiri çalışmazsa son ek araması: son 1, 2, 4… aksiyon (zincirin en çok dörtte biri;
   daha büyüğünü ddmin'in ilk bölmesi zaten dener).
4. ddmin (Zeller & Hildebrandt 2002): zincir n parçaya bölünür; önce tek parça, sonra parçanın tümleyeni
   denenir; çalışan küçük küme alınıp n azaltılır, hiçbiri çalışmazsa n iki katına çıkar. Aynı alt küme
   iki kez denenmez (önbellek).

Cihazda bir deneme rastlantıyla başarısız olabilir (zamanlama): bu yalnızca küçültmeyi kaçırtır, yanlış
bir "minimal" zincir üretmez — kabul edilen her küme gerçekten bulguyu üretmiştir.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

from aegis.core.clock import Clock


@dataclass
class MinimizeResult:
    original: tuple[str, ...]
    minimal: tuple[str, ...]
    attempts: int
    reproduced: bool  # tam zincir bulguyu üretti mi (hayırsa minimal = original)
    complete: bool  # ddmin 1-minimal noktaya ulaştı mı (bütçe bitmeden)
    elapsed_s: float
    log: list[tuple[int, bool]] = field(default_factory=list)  # (deneme küme boyu, sonuç)

    @property
    def reduction(self) -> float:
        """Kısalma oranı: 0.75 → zincir %75 kısaldı."""
        if not self.original:
            return 0.0
        return 1.0 - len(self.minimal) / len(self.original)


class _Budget(Exception):
    pass


class Minimizer:
    def __init__(
        self,
        test: Callable[[tuple[str, ...]], bool],
        clock: Clock,
        max_attempts: int = 30,
        time_budget_s: float | None = None,
        hints: Sequence[tuple[str, ...]] = (),
    ) -> None:
        self.hints = tuple(hints)
        self._test = test
        self._clock = clock
        self.max_attempts = max_attempts
        self.time_budget_s = time_budget_s
        self._cache: dict[tuple[str, ...], bool] = {}
        self._log: list[tuple[int, bool]] = []
        self._t0 = 0.0

    def run(self, chain: Sequence[str]) -> MinimizeResult:
        original = tuple(chain)
        self._t0 = self._clock.now()
        best = original
        reproduced = False
        complete = False
        try:
            reproduced = self._try(original)
            if reproduced:
                best = self._hinted(original) or self._suffix(original)
                best = self._ddmin(best)
                complete = True
        except _Budget:
            best = min((c for c, ok in self._cache.items() if ok), key=len, default=original)
        return MinimizeResult(
            original=original,
            minimal=best if reproduced else original,
            attempts=len(self._log),
            reproduced=reproduced,
            complete=complete,
            elapsed_s=round(self._clock.now() - self._t0, 3),
            log=list(self._log),
        )

    # ------------------------------------------------------------ adımlar
    def _try(self, subset: tuple[str, ...]) -> bool:
        if subset in self._cache:
            return self._cache[subset]
        if len(self._log) >= self.max_attempts:
            raise _Budget
        if self.time_budget_s is not None and self._clock.now() - self._t0 >= self.time_budget_s:
            raise _Budget
        ok = bool(self._test(subset))
        self._cache[subset] = ok
        self._log.append((len(subset), ok))
        return ok

    def _hinted(self, chain: tuple[str, ...]) -> tuple[str, ...] | None:
        members = set(chain)
        for hint in sorted((h for h in self.hints if set(h) <= members), key=len):
            if 0 < len(hint) < len(chain) and self._try(hint):
                return hint
        return None

    def _suffix(self, chain: tuple[str, ...]) -> tuple[str, ...]:
        size = 1
        while size <= len(chain) // 4:
            tail = chain[-size:]
            if self._try(tail):
                return tail
            size *= 2
        return chain

    def _ddmin(self, chain: tuple[str, ...]) -> tuple[str, ...]:
        current = chain
        n = 2
        while len(current) >= 2:
            chunks = _split(current, n)
            reduced = False
            for chunk in chunks:
                if self._try(chunk):
                    current, n, reduced = chunk, 2, True
                    break
            if not reduced and n > 2:
                for i in range(len(chunks)):
                    complement = tuple(a for j, c in enumerate(chunks) if j != i for a in c)
                    if self._try(complement):
                        current, n, reduced = complement, max(n - 1, 2), True
                        break
            if not reduced:
                if n >= len(current):
                    break
                n = min(n * 2, len(current))
        return current


def _split(chain: tuple[str, ...], n: int) -> list[tuple[str, ...]]:
    """`chain`'i n'e yakın eşit, sırası korunmuş parçaya böler."""
    size, extra = divmod(len(chain), n)
    out: list[tuple[str, ...]] = []
    start = 0
    for i in range(n):
        end = start + size + (1 if i < extra else 0)
        if end > start:
            out.append(chain[start:end])
        start = end
    return out
