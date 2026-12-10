"""Çoklu dize arama — Aho-Corasick (ADR 0010).

Canary'ler sistem loglarında, depolama dosyalarında ve (A13) ağ akışlarında aranır. Aranan dize
sayısı koşu boyunca yüzlere çıkabilir; her satırı her dizeyle ayrı ayrı karşılaştırmak yerine tek
geçişte tüm eşleşmeler bulunur. Ek bağımlılık istememek için saf Python uygulamasıdır: otomaton
bir kez kurulur, metin uzunluğu + eşleşme sayısıyla orantılı sürede taranır.

Hem sürücüler (log/depolama) hem motor (canary kayıt defteri) kullandığı için `core`'dadır.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Iterable
from dataclasses import dataclass


@dataclass(frozen=True)
class Match:
    value: str  # eşleşen aranan dize
    start: int
    end: int  # dahil değil


class AhoCorasick:
    """Değişmez otomaton. Boş dizeler yok sayılır; tekrarlar bir kez sayılır."""

    def __init__(self, values: Iterable[str]) -> None:
        self.values: tuple[str, ...] = tuple(dict.fromkeys(v for v in values if v))
        self._goto: list[dict[str, int]] = [{}]
        self._fail: list[int] = [0]
        self._out: list[tuple[str, ...]] = [()]
        for value in self.values:
            self._insert(value)
        self._build()

    def __bool__(self) -> bool:
        return bool(self.values)

    def _insert(self, value: str) -> None:
        node = 0
        for ch in value:
            nxt = self._goto[node].get(ch)
            if nxt is None:
                nxt = len(self._goto)
                self._goto[node][ch] = nxt
                self._goto.append({})
                self._fail.append(0)
                self._out.append(())
            node = nxt
        self._out[node] = (*self._out[node], value)

    def _build(self) -> None:
        queue: deque[int] = deque()
        for child in self._goto[0].values():
            queue.append(child)
        while queue:
            node = queue.popleft()
            for ch, child in self._goto[node].items():
                queue.append(child)
                fail = self._fail[node]
                while fail and ch not in self._goto[fail]:
                    fail = self._fail[fail]
                target = self._goto[fail].get(ch, 0)
                self._fail[child] = target if target != child else 0
                self._out[child] = self._out[child] + self._out[self._fail[child]]

    def find_all(self, text: str) -> list[Match]:
        """Tüm (örtüşenler dahil) eşleşmeler, bitiş konumuna göre sıralı."""
        if not self.values or not text:
            return []
        out: list[Match] = []
        node = 0
        goto, fail, outputs = self._goto, self._fail, self._out
        for index, ch in enumerate(text):
            while node and ch not in goto[node]:
                node = fail[node]
            node = goto[node].get(ch, 0)
            for value in outputs[node]:
                end = index + 1
                out.append(Match(value, end - len(value), end))
        return out

    def contains_any(self, text: str) -> bool:
        if not self.values or not text:
            return False
        node = 0
        goto, fail, outputs = self._goto, self._fail, self._out
        for ch in text:
            while node and ch not in goto[node]:
                node = fail[node]
            node = goto[node].get(ch, 0)
            if outputs[node]:
                return True
        return False

    def found_values(self, text: str) -> list[str]:
        """Metinde geçen farklı dizeler (ilk görülme sırasıyla)."""
        return list(dict.fromkeys(m.value for m in self.find_all(text)))
