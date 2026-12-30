"""Kurtarma merdiveni — TDD-1 §11.1.

En ucuz adımdan başlanır; her adım bir `recovery` olayıdır (`reason`, `step`, ek alanlar):

    1. Sistem diyaloğu            → sürücü `get_screen` içinde kapatır (A4)
    2. Hedef dışındaysak          → BACK (en fazla 2), sonra FOREGROUND        [left_target_app]
                                  (BACK'in döndürmediği görülen uygulamada doğrudan FOREGROUND)
    3. Süreç ölü                  → LAUNCH; uygulamayı geri getirmiyorsa RESTART [app_died]
    4. Ekran N aksiyondur donuk   → BACK; etkisizse RESTART                    [ui_stuck]
    4b. Hiç çıkışı görülmemiş ekranda çok uzun kalındı → RESTART               [trapped_screen]
    5. Başlatmada aynı çökme art arda `crash_loop_threshold` kez (çökme döngüsü)
                                  → CLEAR_DATA + setup flow'lar
    6. Hâlâ                       → SNAPSHOT (yetenek varsa) ya da REINSTALL
    7. Sürücü yanıt vermiyor      → sürücüyü yeniden bağla                     [driver_error]
    8. Olmadı                     → koşuyu bitir (rapor yine üretilir)

Merdiven platform bilmez: işi `RecoveryHost` (orkestratör) yapar, merdiven yalnızca sırayı ve çökme
döngüsü sayacını yönetir. Ardışık kurtarma sınırı (`max_recoveries`) orkestratörün bütçesindedir.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Protocol

from aegis.core.fingerprint import normalize_java_stack, normalize_native_backtrace
from aegis.core.models import ActionResult, ActionType, Capability, ResetLevel, ScreenState
from aegis.engine.screen_abstraction import content_digest

MAX_BACKS = 2
MAX_FUTILE_LAUNCHES = 3  # uygulamayı ekrana getirmeyen bu kadar kurtarmadan sonra LAUNCH yerine RESTART


class Problem(StrEnum):
    LEFT_APP = "left_target_app"
    APP_DIED = "app_died"
    STUCK = "ui_stuck"
    TRAPPED = "trapped_screen"
    DRIVER = "driver_error"


@dataclass(frozen=True)
class RecoveryOutcome:
    ok: bool
    stop_reason: str | None = None  # ok=False iken koşunun bitiş sebebi


class RecoveryHost(Protocol):
    def capabilities(self) -> frozenset[Capability]: ...

    def rec_screen(self) -> ScreenState:
        """Ekranı okur (soyutlanmış ve olay günlüğüne yazılmış)."""
        ...

    def rec_act(self, action_type: ActionType) -> ActionResult:
        """`origin="recovery"` aksiyonu yapar (BACK, FOREGROUND)."""
        ...

    def rec_launch(self) -> list[str]:
        """Uygulamayı başlatır (+ after_launch akışları); başlatma çökmelerinin anahtarları."""
        ...

    def rec_reset(self, level: ResetLevel) -> list[str]:
        """Sıfırlar ve başlatır (+ ilgili akışlar); başlatma çökmelerinin anahtarları."""
        ...

    def rec_reconnect(self) -> bool: ...

    def rec_alive(self) -> bool: ...

    def rec_event(self, reason: str, step: str, **data: Any) -> None: ...


def crash_key(device_event: dict[str, Any], app_id: str | None) -> str:
    """Çökme olayının normalize anahtarı (çökme döngüsü tespiti için; oracle ile aynı normalizasyon)."""
    raw = str(device_event.get("raw", ""))
    meta = device_event.get("metadata") or {}
    if device_event.get("type") == "crash_native":
        key = normalize_native_backtrace(raw)
        return str(meta.get("signal") or key) if key == "SIG?" else key
    key = normalize_java_stack(raw, [app_id] if app_id else [])
    if key == "unknown":
        key = str(
            meta.get("root_exception") or meta.get("exception") or device_event.get("summary") or "unknown"
        )
    return key


def background_start_refused(device_event: dict[str, Any]) -> bool:
    """Çökme, sistemin arka planda servis başlatmayı reddetmesinden mi (TDD-2 §9.2; ADR 0028)?"""
    return bool((device_event.get("metadata") or {}).get("background_start_refused"))


DRIVER_RESTART_AFTER = 2  # art arda bu kadar kurtarmadan sonraki sürücü hatası uygulamayı yeniden başlatır


class RecoveryLadder:
    def __init__(self, host: RecoveryHost, crash_loop_threshold: int = 3) -> None:
        self.host = host
        self.threshold = crash_loop_threshold
        self._launch_crashes: list[str] = []  # art arda başlatma çökmeleri (başarılı başlatmada sıfırlanır)
        self.crash_loops = 0
        self._back_useless: set[str] = set()  # BACK'le dönülmeyen, FOREGROUND'la dönülen uygulamalar

    def recover(self, problem: Problem, **detail: Any) -> RecoveryOutcome:
        if problem is Problem.LEFT_APP:
            return self._left_app(detail)
        if problem is Problem.APP_DIED:
            stubborn = int(detail.get("futile", 0) or 0) > MAX_FUTILE_LAUNCHES
            if stubborn and Capability.RESET_RESTART in self.host.capabilities():
                return self._reset(problem.value, ResetLevel.RESTART)
            return self._relaunch(problem.value)
        if problem is Problem.STUCK:
            return self._stuck(detail)
        if problem is Problem.TRAPPED:
            return self._reset(problem.value, ResetLevel.RESTART, **detail)
        return self._driver(detail)

    # ------------------------------------------------------------ basamaklar
    def _left_app(self, detail: dict[str, Any]) -> RecoveryOutcome:
        reason = Problem.LEFT_APP.value
        caps = self.host.capabilities()
        app = str(detail.get("foreground_app") or "")
        if app in self._back_useless:
            if self._foreground(reason, detail):
                return RecoveryOutcome(True)
            self._back_useless.discard(app)
        if Capability.BACK in caps:
            for attempt in range(1, MAX_BACKS + 1):
                self.host.rec_act(ActionType.BACK)
                if self.host.rec_screen().is_target_app:
                    self.host.rec_event(reason, "back", attempt=attempt, **detail)
                    return RecoveryOutcome(True)
        if Capability.BACKGROUND_FOREGROUND in caps and self._foreground(reason, detail):
            if app and Capability.BACK in caps:
                self._back_useless.add(app)  # ör. ana ekran: BACK orada hiçbir şey yapmaz
            return RecoveryOutcome(True)
        if not self.host.rec_alive():
            return self._relaunch(reason)
        return self._reset(reason, ResetLevel.RESTART)

    def _foreground(self, reason: str, detail: dict[str, Any]) -> bool:
        result = self.host.rec_act(ActionType.FOREGROUND)
        if not (result.ok and self.host.rec_screen().is_target_app):
            return False
        self.host.rec_event(reason, "foreground", **detail)
        return True

    def _stuck(self, detail: dict[str, Any]) -> RecoveryOutcome:
        reason = Problem.STUCK.value
        before = self.host.rec_screen()
        if Capability.BACK in self.host.capabilities():
            self.host.rec_act(ActionType.BACK)
            after = self.host.rec_screen()
            if after.screen_hash != before.screen_hash or content_digest(after) != content_digest(before):
                # Kimlik yazıları ve liste uzunluğunu içermez: aynı kimlikle bambaşka sayfa açılabilir.
                self.host.rec_event(reason, "back", back_effective=True, **detail)
                return RecoveryOutcome(True)
        self.host.rec_event(reason, "back", back_effective=False, **detail)
        return self._reset(reason, ResetLevel.RESTART, stuck_screen=before.screen_hash)

    def _driver(self, detail: dict[str, Any]) -> RecoveryOutcome:
        reason = Problem.DRIVER.value
        streak = int(detail.pop("consecutive", 0) or 0)
        ok = self.host.rec_reconnect()
        self.host.rec_event(reason, "reconnect", ok=ok, **detail)
        if not ok:
            return RecoveryOutcome(False, "driver_unresponsive")
        if streak >= DRIVER_RESTART_AFTER:
            # (W9) Yeniden bağlanma "başarılı" ama okuma yine düşüyor (donmuş uygulamada UIA zaman aşımı,
            # Electron'da kalıcı UIA hatası): bağlantı değil uygulama sorunludur → yeniden başlat.
            return self._reset(reason, ResetLevel.RESTART)
        return RecoveryOutcome(True)

    def _relaunch(self, reason: str) -> RecoveryOutcome:
        crashes = self.host.rec_launch()
        self.host.rec_event(reason, "launch", launch_crashed=bool(crashes))
        return self._after_launch(reason, crashes)

    def _reset(self, reason: str, level: ResetLevel, **extra: Any) -> RecoveryOutcome:
        crashes = self.host.rec_reset(level)
        self.host.rec_event(reason, level.value, launch_crashed=bool(crashes), **extra)
        return self._after_launch(reason, crashes)

    # ------------------------------------------------------------ çökme döngüsü
    def _after_launch(self, reason: str, crashes: list[str]) -> RecoveryOutcome:
        if not crashes:
            self._launch_crashes = []
            return RecoveryOutcome(True)
        self._launch_crashes.append(crashes[0])
        recent = self._launch_crashes[-self.threshold :]
        if len(recent) < self.threshold or len(set(recent)) != 1:
            return RecoveryOutcome(True)  # sonraki tick süreç ölü görür ve yeniden başlatır
        return self._crash_loop(reason, recent[0])

    def _crash_loop(self, reason: str, key: str) -> RecoveryOutcome:
        self.crash_loops += 1
        self._launch_crashes = []
        self.host.rec_event(reason, "crash_loop_detected", fingerprint_key=key, launches=self.threshold)
        caps = self.host.capabilities()
        levels = [ResetLevel.CLEAR_DATA] if Capability.RESET_CLEAR_DATA in caps else []
        if Capability.RESET_SNAPSHOT in caps:
            levels.append(ResetLevel.SNAPSHOT)
        elif Capability.RESET_REINSTALL in caps:
            levels.append(ResetLevel.REINSTALL)
        for level in levels:
            crashes = self.host.rec_reset(level)
            self.host.rec_event(reason, level.value, launch_crashed=bool(crashes), crash_loop=True)
            if not crashes:
                return RecoveryOutcome(True)
        self.host.rec_event(reason, "give_up", fingerprint_key=key, persistent=True)
        return RecoveryOutcome(False, "crash_loop")
