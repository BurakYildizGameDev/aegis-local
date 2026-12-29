"""Tükenen fazın erken bitirilmesi (ADR 0082).

Ölçüldü (487 gerçek uygulama kaydı): 78 keşifte hem son yeni ekrandan hem son yeni aksiyondan sonra 45
saniyeden uzun süre geçti; araç aynı birkaç düğmeyi ortalama 94 saniye daha yineledi. Fuzz ve stres dakikada
keşfin iki katından fazla bulgu veriyor: artan süre onlara bırakılır.
"""

from __future__ import annotations

from aegis.core.models import Action
from aegis.engine.screen_graph import action_signature

IDLE_S = 60.0  # takılan keşif 45. saniyede başka sayfa açabilir (ADR 0081); önce o denenir
IDLE_SHARE = 0.1  # uzun koşuda eşik fazın bu kadarıdır
MIN_ACTIONS = 10  # yavaş cihazda birkaç uzun eylem tükenme sayılmaz


class IdleWatch:
    def __init__(self) -> None:
        self._screens: set[str] = set()
        self._tried: set[tuple[str, str]] = set()
        self._since = 0.0
        self._actions = 0

    def restart(self, now: float) -> None:
        """Yeni faz başladı ya da başka bir iş (ör. sızıntı denemesi) sürüyor: süre baştan sayılır."""
        self._since, self._actions = now, 0

    def on_screen(self, screen_hash: str, now: float) -> None:
        if screen_hash not in self._screens:
            self._screens.add(screen_hash)
            self.restart(now)

    def on_action(self, screen_hash: str, action: Action, now: float) -> None:
        """Aynı ekranda daha önce yapılmamış aksiyon süreyi baştan başlatır. Fuzz vakası hep yenidir."""
        key = (screen_hash, action_signature(action))
        self._actions += 1
        if action.origin == "fuzzer" or key not in self._tried:
            self._tried.add(key)
            self.restart(now)

    def exhausted(self, now: float, phase_s: float) -> bool:
        return self._actions >= MIN_ACTIONS and now - self._since >= max(IDLE_S, phase_s * IDLE_SHARE)
