"""Keşifte donanım tuşları (ADR 0099).

Bazı ekranlar ses tuşunu kendisi işler, menüler yön tuşuyla gezilir. Dokunma bu kodu hiç çalıştırmaz.
"""

from __future__ import annotations

from collections.abc import Sequence

from aegis.core.models import Action, ActionType, DeviceInfo, ElementType, ScreenState

SCREEN_KEYS = ("volume_up", "volume_down")  # ikincisi sesi eski düzeyine getirir
MENU_KEYS = ("dpad_down", "dpad_left")  # ilki satır seçer, ikincisi menüyü kapatmayı ister
SCREEN_AFTER = 5  # pencerede bu kadar karar verildikten sonra: ekran kurulmuş, içeriği gelmiş olur
MENU_AFTER = 2  # menü bu kaçıncı görülüşünde: tuş menüyü kapatabilir, ilk görülüş dokunmaya kalır
MENUS = 4  # pencere başına tuş denenen menü
MENU_WIDTH = 0.95  # menü ekranın kısa kenarından dardır


class HardwareKeys:
    def __init__(self) -> None:
        self._short_side = 0
        self._windows: set[str] = set()  # ses tuşu denenen pencereler
        self._menus: dict[str, set[str]] = {}  # pencere → yön tuşu denenen menü ekranları
        self._seen: dict[str, int] = {}  # menü ekranı → görülme sayısı
        self._queue: list[str] = []
        self._queue_menu: str | None = None  # sıradaki tuşlar yalnız bu menüde geçerli

    def on_device(self, device: DeviceInfo) -> None:
        self._short_side = min(device.screen_width, device.screen_height)

    def next_action(self, screen: ScreenState, window: str, decisions: int) -> Action | None:
        """Sırası gelen tuş; yoksa None. `decisions`: bu pencerede verilen karar sayısı."""
        if not screen.is_target_app or not window:
            self._queue = []
            return None
        here = screen.screen_hash
        if self._queue and self._queue_menu in (None, here):
            return _press(self._queue.pop(0))
        self._queue = []
        if self._is_menu(screen):
            self._seen[here] = self._seen.get(here, 0) + 1
            menus = self._menus.setdefault(window, set())
            if here in menus or len(menus) >= MENUS or self._seen[here] < MENU_AFTER:
                return None
            menus.add(here)
            return self._start(MENU_KEYS, here)
        if window in self._windows or decisions < SCREEN_AFTER:
            return None
        self._windows.add(window)
        return self._start(SCREEN_KEYS, None)

    def _start(self, keys: Sequence[str], menu: str | None) -> Action:
        self._queue, self._queue_menu = list(keys[1:]), menu
        return _press(keys[0])

    def _is_menu(self, screen: ScreenState) -> bool:
        """Ekranı kaplamayan pencerede liste: açılır menü ya da seçim listesi."""
        if not self._short_side or not any(e.element_type is ElementType.LIST for e in screen.elements):
            return False
        left = min(e.bounds.x1 for e in screen.elements)
        right = max(e.bounds.x2 for e in screen.elements)
        return right - left < MENU_WIDTH * self._short_side


def _press(key: str) -> Action:
    return Action(action_id="", type=ActionType.KEY, params={"key": key}, origin="explorer")
