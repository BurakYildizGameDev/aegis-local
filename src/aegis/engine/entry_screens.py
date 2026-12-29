"""Takılan keşfe yeni başlangıç sayfası (ADR 0081).

COMPONENTS fazı dışa açık activity'leri doğrudan başlatır, keşif bu sayfaları bilmiyordu. Ölçüldü (372 gerçek
uygulama kaydı): 95'inde keşfin son 90 saniyesi yeni ekran getirmedi, 46 uygulamada üzerinde denetim olan
81 sayfaya keşif hiç girmedi.

Extra'sız başlatmayla açılan sayfalar not edilir. Keşif `STALE_S` boyunca yeni ekran görmezse penceresi henüz
görülmemiş bir sayfa açılır; her sayfa en çok bir kez.
"""

from __future__ import annotations

from aegis.core.models import Action, ActionType, ScreenState

STALE_S = 45.0
MIN_LEFT_S = 20.0  # fazın sonunda açılan sayfa gezilemez
MIN_CONTROLS = 2


class EntryScreens:
    def __init__(self) -> None:
        self._entries: dict[str, tuple[Action, str]] = {}  # bileşen → (başlatma, açtığı pencere)
        self._windows: set[str] = set()  # keşifte girilen pencereler
        self._screens: set[str] = set()
        self._last_new: float | None = None

    def note(self, action: Action, screen: ScreenState) -> None:
        """Başarılı bileşen vakasından sonra görülen ekran."""
        if (
            action.type is not ActionType.START_COMPONENT
            or action.params.get("kind") != "activity"
            or action.params.get("extras")
            or not screen.is_target_app
        ):
            return
        controls = sum(e.enabled and (e.clickable or e.editable or e.checkable) for e in screen.elements)
        if controls >= MIN_CONTROLS:
            self._entries.setdefault(str(action.params["component"]), (action, screen.window_name))

    def next_action(self, screen: ScreenState, now: float, left_s: float) -> Action | None:
        """Keşfin her adımında çağrılır; takılma yoksa None."""
        self._windows.add(screen.window_name)
        if self._last_new is None or screen.screen_hash not in self._screens:
            self._screens.add(screen.screen_hash)
            self._last_new = now
            return None
        if now - self._last_new < STALE_S or left_s < MIN_LEFT_S:
            return None
        while self._entries:
            action, window = self._entries.pop(next(iter(self._entries)))
            if window not in self._windows:
                self._last_new = now  # sayfaya da aynı süre tanınır
                params = {**action.params, "entry_screen": True}
                return Action(action_id="", type=action.type, params=params, origin="explorer")
        return None
