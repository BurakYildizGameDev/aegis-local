"""Boş (tek renk) kalan oyun ekranı — Faz 22b, ADR 0057.

Yalnız ağaçsız ekranda ve daha önce içerik göstermiş pencerede bakılır: ekran görüntüsü yasaklı (FLAG_SECURE)
pencere de siyah görünür, ama hiç içerik göstermez.
"""

from __future__ import annotations

from typing import Any

BLANK_S = 10.0  # yükleme ve geçiş ekranı bundan kısa sürer
BLANK_ACTIONS = 5  # bu arada en az bu kadar aksiyon yapılmış olmalı


class BlankWatch:
    def __init__(self) -> None:
        self._drawn: set[str] = set()  # görüntüsünde içerik görülmüş pencereler
        self._window: str | None = None
        self._since = 0.0
        self._first_action = 0
        self._told = False

    def restarted(self) -> None:
        """Uygulama yeniden başlatıldı: açılıştaki siyah ekranlar tek bir boşluk gibi toplanmaz."""
        self._window = None

    def observe(self, window: str, blank: bool | None, now: float, actions: int) -> dict[str, Any] | None:
        """`blank` None: görüntüye bakılmadı. Boşluk süresi dolduğunda bir kez bilgi döner."""
        if blank is False:
            self._drawn.add(window)
        if not blank or window not in self._drawn:
            self._window = None
            return None
        if window != self._window:
            self._window, self._since, self._first_action, self._told = window, now, actions, False
            return None
        seconds, done = now - self._since, actions - self._first_action
        if self._told or seconds < BLANK_S or done < BLANK_ACTIONS:
            return None
        self._told = True
        return {"window_name": window, "since": self._since, "seconds": round(seconds, 1), "actions": done}
