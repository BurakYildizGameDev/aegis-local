"""Windows eylemlerini güvenli biçimde masaüstüne iletir."""

from __future__ import annotations

import time
from collections.abc import Callable
from itertools import pairwise
from typing import Any

from aegis.core.clock import Clock
from aegis.core.config import WindowsSection
from aegis.core.models import Action, ActionResult, ActionType, ElementType, ResetLevel, ScreenState
from aegis.drivers.base import UNSUPPORTED
from aegis.drivers.locator import LocatorResolver, Resolution
from aegis.drivers.windows import dialogs, keys, win32
from aegis.drivers.windows.process import AppProcess, window_owned
from aegis.drivers.windows.uia import UiaClient

ELEMENT_NOT_FOUND = "ELEMENT_NOT_FOUND"
TARGET_NOT_FOREGROUND = "TARGET_NOT_FOREGROUND"


class WinInputPerformer:
    def __init__(
        self,
        proc: AppProcess,
        uia: UiaClient,
        cfg: WindowsSection,
        clock: Clock,
        launch: Callable[[], None] | None = None,
        reset: Callable[[ResetLevel], None] | None = None,
        on_back_close: Callable[[], None] | None = None,
    ) -> None:
        self.proc, self.uia, self.cfg, self.clock = proc, uia, cfg, clock
        self.launch, self.reset = launch, reset
        self.on_back_close = on_back_close

    def perform(self, action: Action, screen: ScreenState) -> ActionResult:
        started = self.clock.now()
        extra: dict[str, Any] = {}
        try:
            extra = self._perform(action, screen)
            result = {"ok": True, **extra}
        except _Refused as exc:
            result = {"ok": False, "error_code": exc.code, "error_detail": str(exc)}
        except Exception as exc:
            result = {
                "ok": False,
                "error_code": "ACTION_FAILED",
                "error_detail": f"{type(exc).__name__}: {exc}",
            }
        return ActionResult(
            action_id=action.action_id, started_at=started, ended_at=self.clock.now(), **result
        )

    def _perform(self, action: Action, screen: ScreenState) -> dict[str, Any]:
        kind = action.type
        if kind is ActionType.WAIT:
            self.clock.sleep(max(0, float(action.params.get("ms", 0))) / 1000)
            return {}
        if kind is ActionType.LAUNCH:
            if self.launch is None:
                raise _Refused(UNSUPPORTED)
            self.launch()
            return {}
        if kind is ActionType.RESET:
            if self.reset is None:
                raise _Refused(UNSUPPORTED)
            self.reset(ResetLevel(str(action.params.get("level", "restart"))))
            return {}
        if kind in {
            ActionType.ROTATE,
            ActionType.OPEN_DEEP_LINK,
            ActionType.START_COMPONENT,
            ActionType.SYSTEM,
        }:
            raise _Refused(UNSUPPORTED)
        if kind is ActionType.BACK:
            return self._back(action, screen)
        if kind in {ActionType.BACKGROUND, ActionType.FOREGROUND}:
            if not self._ensure_target():
                raise _Refused(TARGET_NOT_FOREGROUND)
            for window in self.proc.windows():
                if kind is ActionType.BACKGROUND:
                    win32.minimize(window.hwnd)
                else:
                    win32.restore(window.hwnd)
                    win32.activate(window.hwnd)
            return {"achieved": {"method": kind.value}}
        if not self._ensure_target():
            raise _Refused(TARGET_NOT_FOREGROUND)
        if kind in {
            ActionType.TAP,
            ActionType.LONG_PRESS,
            ActionType.RAPID_TAP,
            ActionType.INPUT_TEXT,
            ActionType.CLEAR_TEXT,
        }:
            found = self._resolve(action, screen)
            assert found is not None
            x, y = found.bounds.center
            if kind is ActionType.TAP:
                win32.mouse_click(x, y)
            elif kind is ActionType.LONG_PRESS:
                win32.mouse_click(x, y, "right")
            elif kind is ActionType.RAPID_TAP:
                return self._rapid(action, found)
            elif kind is ActionType.INPUT_TEXT:
                return self._text(action, found, action.payload or "")
            else:
                return self._text(action, found, "", clear=True)
            return self._resolved(found)
        if kind is ActionType.KEY:
            name = str(action.params.get("key") or action.payload or "enter")
            try:
                events = keys.combo_events(name)
            except ValueError as exc:
                raise _Refused(UNSUPPORTED, str(exc)) from exc
            win32.send_key_events(events)
            return {"achieved": {"key": name}}
        if kind is ActionType.SCROLL:
            found = self._resolve(action, screen, required=False)
            x, y = found.bounds.center if found else self._window_center()
            direction = str(action.params.get("direction", "down")).lower()
            clicks = int(action.params.get("clicks", 3))
            if direction in {"down", "forward"}:
                clicks = -abs(clicks)
                horizontal = False
            elif direction in {"up", "backward"}:
                clicks, horizontal = abs(clicks), False
            elif direction == "left":
                clicks, horizontal = -abs(clicks), True
            elif direction == "right":
                clicks, horizontal = abs(clicks), True
            else:
                raise _Refused(UNSUPPORTED, "Kaydırma yönü bilinmiyor")
            win32.mouse_wheel(x, y, clicks, horizontal)
            return self._resolved(found) if found else {}
        if kind is ActionType.SWIPE:
            x1, y1, x2, y2 = self._swipe_points(action)
            win32.mouse_drag(x1, y1, x2, y2, float(action.params.get("duration_s", 0.3)))
            return {"achieved": {"from": [x1, y1], "to": [x2, y2]}}
        raise _Refused(UNSUPPORTED)

    def _ensure_target(self) -> bool:
        pids = self.proc.pids()
        fg = win32.foreground_window()
        info = win32.window_info(fg) if fg else None
        if info is not None and window_owned(info, pids):
            return True
        windows = self.proc.windows()
        if windows:
            win32.activate(windows[0].hwnd)
            fg = win32.foreground_window()
            info = win32.window_info(fg) if fg else None
        return bool(info is not None and window_owned(info, self.proc.pids()))

    def _resolve(self, action: Action, screen: ScreenState, required: bool = True) -> Resolution | None:
        if action.target is None:
            if required:
                raise _Refused(ELEMENT_NOT_FOUND, "Aksiyon hedefi belirtilmedi")
            return None
        found = LocatorResolver.resolve(action.target, screen)
        if found is None and required:
            raise _Refused(ELEMENT_NOT_FOUND, "Hedef öğe bulunamadı")
        return found

    @staticmethod
    def _resolved(found: Resolution) -> dict[str, Any]:
        return {"resolved_bounds": found.bounds, "resolved_by": found.resolved_by}

    def _rapid(self, action: Action, found: Resolution) -> dict[str, Any]:
        count = max(0, int(action.params.get("count", 10)))
        interval = max(0, float(action.params.get("interval_ms", 50))) / 1000
        stamps: list[float] = []
        sent = 0
        for _ in range(count):
            if not self._ensure_target():
                break
            stamps.append(time.perf_counter())
            win32.mouse_click(*found.bounds.center)
            sent += 1
            delay = interval - (time.perf_counter() - stamps[-1])
            if delay > 0:
                time.sleep(delay)
        intervals = [round((later - earlier) * 1000) for earlier, later in pairwise(stamps)]
        return {
            **self._resolved(found),
            "achieved": {
                "count": sent,
                "intervals_ms": intervals,
                "target_interval_ms": round(interval * 1000),
                "mean_interval_ms": round(sum(intervals) / len(intervals), 1) if intervals else None,
                "method": "sendinput",
            },
        }

    def _text(self, action: Action, found: Resolution, text: str, clear: bool = False) -> dict[str, Any]:
        x, y = found.bounds.center
        win32.mouse_click(x, y)
        method = "value"
        used_value = False
        if action.params.get("input_method") != "keys":
            used_value = self.uia.set_value(x, y, text, frozenset(self.proc.pids())) is not None
        if not used_value:
            method = "keys"
            win32.send_key_events(keys.combo_events("ctrl+a"))
            events = keys.combo_events("delete") if clear else keys.text_events(text)
            sent = 0
            for chunk in keys.chunk_events(events):
                if not self._ensure_target():
                    raise _Refused(TARGET_NOT_FOREGROUND, f"Metin kısmi gönderildi: {sent}")
                win32.send_key_events(chunk)
                sent += len(chunk)
        node = self.uia.element_at(x, y)
        text_after = (node.value or "")[:4096] if node else None
        return {
            **self._resolved(found),
            "text_after": text_after,
            "achieved": {"method": method, "length": len(text)},
        }

    def _back(self, action: Action, screen: ScreenState) -> dict[str, Any]:
        if not self._ensure_target():
            raise _Refused(TARGET_NOT_FOREGROUND)
        if not screen.is_target_app:
            return {"achieved": {"method": "activate"}}
        hwnd = win32.foreground_window()
        count = max(1, int(action.params.get("count", 1)))
        method = "escape"
        for _ in range(count):
            cancel_names = {dialogs.normalize_label(name) for name in self.cfg.cancel_button_names}
            button = next(
                (
                    element
                    for element in screen.elements
                    if element.element_type is ElementType.BUTTON
                    and dialogs.normalize_label(element.content_desc) in cancel_names
                ),
                None,
            )
            if button:
                win32.mouse_click(*button.bounds.center)
                method = "cancel_button"
                continue
            if self.cfg.back_strategy == "close":
                win32.post_close(hwnd)
                if self.on_back_close:
                    self.on_back_close()
                method = "close"
                continue
            win32.send_key_events(keys.combo_events("escape"))
            method = "escape"
            self.clock.sleep(0.4)
            if win32.foreground_window() == hwnd and self.cfg.back_strategy == "escape_then_close":
                win32.post_close(hwnd)
                if self.on_back_close:
                    self.on_back_close()
                method = "close"
        return {"achieved": {"method": method}}

    def _window_center(self) -> tuple[int, int]:
        windows = self.proc.windows()
        if windows:
            x1, y1, x2, y2 = windows[0].rect
            return (x1 + x2) // 2, (y1 + y2) // 2
        return 0, 0

    def _swipe_points(self, action: Action) -> tuple[int, int, int, int]:
        p = action.params
        if all(key in p for key in ("x1", "y1", "x2", "y2")):
            return int(p["x1"]), int(p["y1"]), int(p["x2"]), int(p["y2"])
        windows = self.proc.windows()
        if not windows:
            raise _Refused(ELEMENT_NOT_FOUND, "Hedef pencere bulunamadı")
        x1, y1, x2, y2 = windows[0].rect
        direction = str(p.get("direction", "up"))
        if direction not in {"up", "down", "left", "right"}:
            raise _Refused(UNSUPPORTED, "Kaydırma yönü bilinmiyor")
        if direction in {"up", "down"}:
            x = (x1 + x2) // 2
            a, b = round(y1 + (y2 - y1) * 0.8), round(y1 + (y2 - y1) * 0.2)
            return (x, a, x, b) if direction == "up" else (x, b, x, a)
        y = (y1 + y2) // 2
        a, b = round(x1 + (x2 - x1) * 0.8), round(x1 + (x2 - x1) * 0.2)
        return (a, y, b, y) if direction == "left" else (b, y, a, y)


class _Refused(Exception):
    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(detail or code)
        self.code = code
