"""Aksiyon eşleme — TDD-2 §6.6.

- `LocatorResolver` (saf): locator → ekrandaki sınırlar; öncelik resource_id → content_desc →
  class+text → structural_path → bounds.
- `InputPerformer`: her `ActionType` için birincil yol (uiautomator2) ve yedek (`adb shell input`).
  `adb shell input text` KULLANILMAZ (boşluk/Unicode/özel karakter sorunları).
- Döndürme yedeği `user_rotation`'ı guard üzerinden değiştirir (K5: ayar yazma yalnızca
  device_state.py'de).
"""

from __future__ import annotations

import hashlib
import itertools
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol

from aegis.core.clock import Clock
from aegis.core.config import AndroidInputConfig
from aegis.core.errors import AegisError, DriverError
from aegis.core.models import Action, ActionResult, ActionType, Bounds, Locator, ScreenState, UIElement
from aegis.drivers.android.adb import AdbClient
from aegis.drivers.android.device_state import DeviceStateGuard
from aegis.drivers.base import UNSUPPORTED

ELEMENT_NOT_FOUND = "ELEMENT_NOT_FOUND"
ACTION_FAILED = "ACTION_FAILED"
TEXT_AFTER_LIMIT = 4096
ROTATION_SETTLE_S = 0.8
_TOTAL_TIME = re.compile(r"^TotalTime:\s*(\d+)", re.MULTILINE)
_KEYS = {
    "enter": "enter",
    "tab": "tab",
    "del": "del",
    "delete": "del",
    "menu": "menu",
    "search": "search",
    "back": "back",
    "home": "home",
    "space": "space",
    "escape": "escape",
}
_KEYCODES = {
    "back": "KEYCODE_BACK",
    "home": "KEYCODE_HOME",
    "enter": "KEYCODE_ENTER",
    "tab": "KEYCODE_TAB",
    "del": "KEYCODE_DEL",
    "menu": "KEYCODE_MENU",
    "search": "KEYCODE_SEARCH",
    "space": "KEYCODE_SPACE",
    "escape": "KEYCODE_ESCAPE",
}
_ORIENTATIONS = {
    "n": "0",
    "natural": "0",
    "l": "1",
    "left": "1",
    "u": "2",
    "upsidedown": "2",
    "r": "3",
    "right": "3",
}


# ---------------------------------------------------------------- locator çözümleme
@dataclass(frozen=True)
class Resolution:
    bounds: Bounds
    resolved_by: str
    element: UIElement | None


class LocatorResolver:
    @staticmethod
    def resolve(locator: Locator, screen: ScreenState) -> Resolution | None:
        elements = screen.elements

        def pick(candidates: list[UIElement], how: str) -> Resolution | None:
            if not candidates:
                return None
            if len(candidates) > 1:  # eşitlikte yapısal yol, sonra en yakın sınır
                same_path = [e for e in candidates if e.locator.structural_path == locator.structural_path]
                candidates = same_path or sorted(
                    candidates, key=lambda e: _distance(e.bounds, locator.bounds)
                )
            chosen = candidates[0]
            return Resolution(chosen.bounds, how, chosen)

        if locator.resource_id:
            found = pick([e for e in elements if e.locator.resource_id == locator.resource_id], "resource_id")
            if found:
                return found
        if locator.content_desc:
            found = pick(
                [e for e in elements if e.locator.content_desc == locator.content_desc], "content_desc"
            )
            if found:
                return found
        if locator.text:
            found = pick(
                [
                    e
                    for e in elements
                    if e.locator.class_name == locator.class_name and e.text == locator.text
                ],
                "text",
            )
            if found:
                return found
        by_path = [
            e
            for e in elements
            if e.locator.structural_path == locator.structural_path
            and e.locator.class_name == locator.class_name
        ]
        if by_path:
            return Resolution(by_path[0].bounds, "structural_path", by_path[0])
        if locator.bounds.is_valid:
            return Resolution(locator.bounds, "bounds", None)
        return None


def _distance(a: Bounds, b: Bounds) -> int:
    (ax, ay), (bx, by) = a.center, b.center
    return abs(ax - bx) + abs(ay - by)


def parse_total_time(am_start_output: str) -> int | None:
    match = _TOTAL_TIME.search(am_start_output)
    return int(match.group(1)) if match else None


def keyboard_shown(dumpsys_input_method: str) -> bool:
    """`InputMethodManagerService.mInputShown` esas alınır. IME servisinin `mIsInputViewShown`
    bayrağı klavye kapandıktan sonra da `true` kalabiliyor (API 30'da ölçüldü) → yalnızca
    `mInputShown` hiç yoksa yedek olarak kullanılır; yanlış BACK uygulamadan çıkarır."""
    if "mInputShown=" in dumpsys_input_method:
        return "mInputShown=true" in dumpsys_input_method
    return "mIsInputViewShown=true" in dumpsys_input_method


def summarize_text(text: str) -> str:
    if len(text) <= TEXT_AFTER_LIMIT:
        return text
    return f"len={len(text)};sha1={hashlib.sha1(text.encode('utf-8')).hexdigest()}"


# ---------------------------------------------------------------- performer
class U2Input(Protocol):
    def click(self, x: int | float, y: int | float) -> Any: ...
    def long_click(self, x: int | float, y: int | float, duration: float = ...) -> Any: ...
    def swipe(
        self, fx: int | float, fy: int | float, tx: int | float, ty: int | float, duration: float | None = ...
    ) -> Any: ...
    def press(self, key: int | str) -> Any: ...
    def set_orientation(self, value: str) -> Any: ...
    def send_keys(self, text: str, clear: bool = ...) -> Any: ...
    def clear_text(self) -> Any: ...
    def __call__(self, **kwargs: Any) -> Any: ...


@dataclass
class AppTarget:
    package: str
    launcher: str | None


class InputPerformer:
    def __init__(
        self,
        device: U2Input,
        adb: AdbClient,
        clock: Clock,
        cfg: AndroidInputConfig,
        app: AppTarget,
        screen_size: tuple[int, int],
        guard: DeviceStateGuard | None = None,
        on_ime_needed: Callable[[], None] | None = None,
        on_reset: Callable[[Action], None] | None = None,
    ) -> None:
        self.d = device
        self.adb = adb
        self.clock = clock
        self.cfg = cfg
        self.app = app
        self.screen_size = screen_size
        self.guard = guard
        self.on_ime_needed = on_ime_needed
        self.on_reset = on_reset
        self.handlers: dict[ActionType, Callable[[Action, ScreenState], dict[str, Any]]] = {
            ActionType.TAP: self._tap,
            ActionType.LONG_PRESS: self._long_press,
            ActionType.INPUT_TEXT: self._input_text,
            ActionType.CLEAR_TEXT: self._clear_text,
            ActionType.SWIPE: self._swipe,
            ActionType.SCROLL: self._scroll,
            ActionType.BACK: lambda a, s: self._key("back"),
            ActionType.KEY: lambda a, s: self._key(str(a.params.get("key") or a.payload or "enter")),
            ActionType.ROTATE: self._rotate,
            ActionType.BACKGROUND: lambda a, s: self._key("home"),
            ActionType.FOREGROUND: self._foreground,
            ActionType.RAPID_TAP: self._rapid_tap,
            ActionType.LAUNCH: lambda a, s: self.launch(),
            ActionType.WAIT: self._wait,
            ActionType.OPEN_DEEP_LINK: self._deep_link,
            ActionType.START_COMPONENT: self._start_component,
            ActionType.RESET: self._reset,
        }

    # ------------------------------------------------------------ giriş noktası
    def perform(self, action: Action, screen: ScreenState) -> ActionResult:
        started = self.clock.now()
        handler = self.handlers.get(action.type)
        if handler is None:
            return self._result(action, started, ok=False, error_code=UNSUPPORTED)
        try:
            extra = handler(action, screen)
        except _NotFound as exc:
            return self._result(
                action, started, ok=False, error_code=ELEMENT_NOT_FOUND, error_detail=str(exc)
            )
        except AegisError as exc:
            return self._result(action, started, ok=False, error_code=ACTION_FAILED, error_detail=str(exc))
        except Exception as exc:  # uiautomator2 / HTTP hataları: kurtarılabilir
            return self._result(
                action,
                started,
                ok=False,
                error_code=ACTION_FAILED,
                error_detail=f"{type(exc).__name__}: {exc}",
            )
        return self._result(action, started, ok=True, **extra)

    def _result(self, action: Action, started: float, **kwargs: Any) -> ActionResult:
        return ActionResult(
            action_id=action.action_id, started_at=started, ended_at=self.clock.now(), **kwargs
        )

    def _resolve(self, action: Action, screen: ScreenState) -> Resolution:
        if action.target is None:
            raise _NotFound("aksiyonun hedefi yok")
        found = LocatorResolver.resolve(action.target, screen)
        if found is None:
            raise _NotFound(f"öğe bulunamadı: {action.target.resource_id or action.target.structural_path}")
        return found

    @staticmethod
    def _resolved(found: Resolution) -> dict[str, Any]:
        return {"resolved_bounds": found.bounds, "resolved_by": found.resolved_by}

    # ------------------------------------------------------------ dokunma
    def _tap(self, action: Action, screen: ScreenState) -> dict[str, Any]:
        found = self._resolve(action, screen)
        x, y = found.bounds.center
        try:
            self.d.click(x, y)
        except Exception:
            self.adb.shell("input", "tap", str(x), str(y))
        return self._resolved(found)

    def _long_press(self, action: Action, screen: ScreenState) -> dict[str, Any]:
        found = self._resolve(action, screen)
        x, y = found.bounds.center
        duration = float(action.params.get("duration_s", 0.8))
        try:
            self.d.long_click(x, y, duration=duration)
        except Exception:
            self.adb.shell("input", "swipe", str(x), str(y), str(x), str(y), str(int(duration * 1000)))
        return self._resolved(found)

    def _rapid_tap(self, action: Action, screen: ScreenState) -> dict[str, Any]:
        """Gerçekleşen aralıklar ölçülür ve `achieved.intervals_ms`'e yazılır (dürüstlük kuralı)."""
        found = self._resolve(action, screen)
        x, y = found.bounds.center
        count = int(action.params.get("count", 20))
        interval_s = float(action.params.get("interval_ms", 50)) / 1000
        stamps: list[float] = []
        for _ in range(count):
            stamps.append(time.perf_counter())
            self.d.click(x, y)
            remaining = interval_s - (time.perf_counter() - stamps[-1])
            if remaining > 0:
                time.sleep(remaining)
        intervals = [round((b - a) * 1000) for a, b in itertools.pairwise(stamps)]
        achieved = {
            "count": count,
            "target_interval_ms": round(interval_s * 1000),
            "intervals_ms": intervals,
            "mean_interval_ms": round(sum(intervals) / len(intervals), 1) if intervals else None,
            "method": "u2_click_loop",
        }
        return {**self._resolved(found), "achieved": achieved}

    # ------------------------------------------------------------ metin
    def _text_target(self, found: Resolution, screen: ScreenState) -> Any | None:
        """Metin alanının seçicisi. Birincil: resource-id + paket + sıra (dokunmadan, klavye açılmaz;
        yatay modda IME'nin tam ekran "extract" alanı da devreye girmez). Yedek: dokun + odaklı öğe."""
        element = found.element
        rid = element.locator.resource_id if element is not None else None
        if rid:
            same = [e for e in screen.elements if e.locator.resource_id == rid]
            instance = same.index(element) if element in same else 0
            selector = self.d(resourceId=rid, packageName=self.app.package, instance=instance)
            # Yatayda tam ekran IME ("extract" modu) alanı ağaçtan gizler: klavyeyi kapatıp yeniden dene.
            if selector.exists or (self.hide_keyboard() and selector.exists):
                return selector
        x, y = found.bounds.center
        self.d.click(x, y)
        self.clock.sleep(0.15)
        focused = self.d(focused=True, packageName=self.app.package)
        return focused if focused.exists else None  # yoksa beklemeden IME yedeğine

    def _input_text(self, action: Action, screen: ScreenState) -> dict[str, Any]:
        payload = action.payload or ""
        found = self._resolve(action, screen)
        target = self._text_target(found, screen)
        method = "set_text"
        try:
            if target is None:
                raise LookupError("odaklı metin alanı yok")
            target.set_text(payload, timeout=15)
        except Exception:
            method = "send_keys"
            if self.on_ime_needed:
                self.on_ime_needed()  # IME değişikliği önce guard'a yazılır
            x, y = found.bounds.center
            self.d.click(x, y)
            self.d.clear_text()
            chunk = self.cfg.long_text_chunk
            for start in range(0, len(payload), chunk):
                self.d.send_keys(payload[start : start + chunk], clear=False)
        text_after: str | None = None
        if target is not None:
            try:
                text_after = str(target.get_text(timeout=5) or "")
            except Exception:
                text_after = None
        if self.cfg.hide_keyboard_after_input:
            self.hide_keyboard()
        extra: dict[str, Any] = {
            **self._resolved(found),
            "achieved": {"method": method, "length": len(payload)},
        }
        if text_after is not None:
            extra["text_after"] = summarize_text(text_after)
            extra["achieved"]["text_after_length"] = len(text_after)  # < length → alan kesti
        return extra

    def _clear_text(self, action: Action, screen: ScreenState) -> dict[str, Any]:
        found = self._resolve(action, screen)
        try:
            target = self._text_target(found, screen)
            if target is None:
                raise LookupError("odaklı metin alanı yok")
            target.clear_text(timeout=5)
        except Exception:
            x, y = found.bounds.center
            self.d.click(x, y)
            self.adb.shell("input", "keyevent", "KEYCODE_MOVE_END")
            self.adb.shell("input", "keyevent", *(["KEYCODE_DEL"] * 64))
        return self._resolved(found)

    def hide_keyboard(self) -> bool:
        """Klavye açıksa BACK. (u2 `hide_keyboard` cihazın IME'sini değiştirdiği için kullanılmaz.)"""
        out = self.adb.shell("dumpsys", "input_method", check=False, timeout_s=10).stdout
        if keyboard_shown(out):
            self._key("back")
            return True
        return False

    # ------------------------------------------------------------ kaydırma
    def _swipe(self, action: Action, screen: ScreenState) -> dict[str, Any]:
        params = action.params
        if all(k in params for k in ("x1", "y1", "x2", "y2")):
            points = (int(params["x1"]), int(params["y1"]), int(params["x2"]), int(params["y2"]))
        else:
            region = Bounds(x1=0, y1=0, x2=self.screen_size[0], y2=self.screen_size[1])
            points = _swipe_points(region, str(params.get("direction", "up")))
        duration = float(params.get("duration_s", 0.3))
        try:
            self.d.swipe(*points, duration=duration)
        except Exception:
            self.adb.shell("input", "swipe", *(str(p) for p in points), str(int(duration * 1000)))
        return {"achieved": {"points": list(points)}}

    def _scroll(self, action: Action, screen: ScreenState) -> dict[str, Any]:
        if action.target is not None:
            found = self._resolve(action, screen)
            region, extra = found.bounds, self._resolved(found)
        else:
            region, extra = Bounds(x1=0, y1=0, x2=self.screen_size[0], y2=self.screen_size[1]), {}
        forward = str(action.params.get("direction", "forward")) in {"forward", "down"}
        points = _swipe_points(region, "up" if forward else "down")
        self.d.swipe(*points, duration=0.3)
        return {**extra, "achieved": {"points": list(points)}}

    # ------------------------------------------------------------ tuşlar ve sistem
    def _key(self, key: str) -> dict[str, Any]:
        name = _KEYS.get(key.lower(), key.lower())
        try:
            self.d.press(name)
        except Exception:
            self.adb.shell("input", "keyevent", _KEYCODES.get(name, name.upper()))
        return {}

    def _rotate(self, action: Action, screen: ScreenState) -> dict[str, Any]:
        wanted = str(action.params.get("orientation") or "")
        if not wanted:  # yön verilmezse portre ↔ yatay
            width, height = self.screen_size
            wanted = "l" if width <= height else "n"
        method = "u2"
        if self.guard is not None:
            # u2'nin set_orientation'ı döndürmeyi dondururken user_rotation/accelerometer_rotation'ı
            # kendisi değiştirir: özgün değerler ÖNCE guard'a (koşu yatayda biterse geri alınsın).
            self.guard.track_setting("system", "user_rotation", "u2 set_orientation")
            self.guard.track_setting("system", "accelerometer_rotation", "u2 set_orientation")
        try:
            self.d.set_orientation(wanted[0])
        except Exception:
            if self.guard is None:
                raise
            method = "user_rotation"
            self.guard.set_setting("system", "accelerometer_rotation", "0")
            self.guard.set_setting("system", "user_rotation", _ORIENTATIONS.get(wanted, "0"))
        self.clock.sleep(ROTATION_SETTLE_S)
        return {"achieved": {"orientation": wanted, "method": method}}

    def _foreground(self, action: Action, screen: ScreenState) -> dict[str, Any]:
        result = self.adb.shell(
            "monkey", "-p", self.app.package, "-c", "android.intent.category.LAUNCHER", "1", check=False
        )
        if result.rc != 0 or "No activities found" in result.output:
            if not self.app.launcher:
                raise DriverError(f"öne getirilemedi: {result.output[-200:]}")
            self.adb.shell("am", "start", "-n", f"{self.app.package}/{self.app.launcher}")
        return {}

    def launch(self) -> dict[str, Any]:
        """`am start -W` → TotalTime (ms); launcher yoksa monkey."""
        if self.app.launcher:
            out = self.adb.shell(
                "am", "start", "-W", "-n", f"{self.app.package}/{self.app.launcher}", timeout_s=60
            )
            if "Error" in out.stdout:
                raise DriverError(f"başlatılamadı: {out.stdout.strip()[-300:]}")
            return {"achieved": {"total_time_ms": parse_total_time(out.stdout)}}
        self.adb.shell("monkey", "-p", self.app.package, "-c", "android.intent.category.LAUNCHER", "1")
        return {}

    def _wait(self, action: Action, screen: ScreenState) -> dict[str, Any]:
        self.clock.sleep(float(action.params.get("ms", 1000)) / 1000)
        return {}

    def _deep_link(self, action: Action, screen: ScreenState) -> dict[str, Any]:
        if not action.payload:
            raise DriverError("deep link URI'si yok")
        out = self.adb.shell(
            "am",
            "start",
            "-W",
            "-a",
            "android.intent.action.VIEW",
            "-d",
            action.payload,
            self.app.package,
            check=False,
            timeout_s=60,
        )
        return {"achieved": {"total_time_ms": parse_total_time(out.stdout), "rc": out.rc}}

    def _start_component(self, action: Action, screen: ScreenState) -> dict[str, Any]:
        component = str(action.params.get("component") or action.payload or "")
        kind = str(action.params.get("kind", "activity"))
        if not component:
            raise DriverError("bileşen adı yok")
        verb = {"activity": "start", "service": "startservice", "receiver": "broadcast"}.get(kind)
        if verb is None:
            raise DriverError(f"bilinmeyen bileşen türü: {kind}")
        extras: list[str] = []
        for key, value in dict(action.params.get("extras") or {}).items():
            extras += ["--es", str(key), str(value)]
        name = component if "/" in component else f"{self.app.package}/{component}"
        out = self.adb.shell("am", verb, "-n", name, *extras, check=False, timeout_s=60)
        return {"achieved": {"rc": out.rc}}

    def _reset(self, action: Action, screen: ScreenState) -> dict[str, Any]:
        if self.on_reset is None:
            raise DriverError("sıfırlama desteklenmiyor")
        self.on_reset(action)
        return {}


class _NotFound(Exception):
    pass


def _swipe_points(region: Bounds, direction: str) -> tuple[int, int, int, int]:
    """Bölgenin %80'i boyunca kaydırma; `up` = parmak yukarı (içerik aşağı kayar)."""
    cx, cy = region.center
    dx = int((region.x2 - region.x1) * 0.4)
    dy = int((region.y2 - region.y1) * 0.4)
    return {
        "up": (cx, cy + dy, cx, cy - dy),
        "down": (cx, cy - dy, cx, cy + dy),
        "left": (cx + dx, cy, cx - dx, cy),
        "right": (cx - dx, cy, cx + dx, cy),
    }.get(direction, (cx, cy + dy, cx, cy - dy))
