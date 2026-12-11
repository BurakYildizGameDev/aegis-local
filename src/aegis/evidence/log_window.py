"""Log penceresi — TDD-1 §16.1, ADR 0022.

`LogBuffer` hedef uygulamanın son `max_age_s` saniyelik log satırlarını (çağıran tarafından
MASKELENMİŞ olarak) tutar; `extract(t0, t1)` bir bulgunun `log_window:-5s:+2s` isteğini karşılar.
"""

from __future__ import annotations

import re
from collections import deque
from dataclasses import dataclass

_WINDOW = re.compile(r"^log_window:(?P<before>[-+]?\d+(?:\.\d+)?)s:(?P<after>[-+]?\d+(?:\.\d+)?)s$")


@dataclass(frozen=True)
class WindowSpec:
    before_s: float  # olaydan önce (pozitif)
    after_s: float  # olaydan sonra (pozitif)


def parse_window(request: str) -> WindowSpec | None:
    """`log_window:-5s:+2s` → (5, 2); biçim uymazsa None."""
    match = _WINDOW.match(request.strip())
    if match is None:
        return None
    return WindowSpec(before_s=abs(float(match["before"])), after_s=abs(float(match["after"])))


class LogBuffer:
    def __init__(self, max_age_s: float = 300.0, max_lines: int = 50_000) -> None:
        self.max_age_s = max_age_s
        self._lines: deque[tuple[float, str]] = deque(maxlen=max_lines)
        self.latest = 0.0

    def add(self, timestamp: float, text: str) -> None:
        self._lines.append((timestamp, text))
        self.latest = max(self.latest, timestamp)
        cutoff = self.latest - self.max_age_s
        while self._lines and self._lines[0][0] < cutoff:
            self._lines.popleft()

    def __len__(self) -> int:
        return len(self._lines)

    def extract(self, t0: float, t1: float, max_lines: int = 2000) -> list[str]:
        """[t0, t1] aralığındaki satırlar (zaman sırasıyla). Sınır aşılırsa sondakiler tutulur: hata
        çoğunlukla pencerenin sonundadır; kesilen satır sayısı ilk satırda belirtilir."""
        picked = [text for ts, text in sorted(self._lines, key=lambda x: x[0]) if t0 <= ts <= t1]
        if len(picked) > max_lines:
            dropped = len(picked) - max_lines
            return [f"… ({dropped} satır kesildi)", *picked[-max_lines:]]
        return picked
