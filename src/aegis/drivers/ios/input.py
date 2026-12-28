"""Aksiyonlar → WebDriverAgent ve simctl — ADR 0052 §4. Hiçbiri istisna sızdırmaz."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any, Protocol

from aegis.core.errors import AegisError, DriverError
from aegis.core.intents import padded_uri
from aegis.core.models import Action, ActionResult, ActionType, Bounds, ResetLevel, ScreenState
from aegis.drivers.base import UNSUPPORTED
from aegis.drivers.ios import wda as w
from aegis.drivers.locator import LocatorResolver, Resolution

ELEMENT_NOT_FOUND = "ELEMENT_NOT_FOUND"
ACTION_FAILED = "ACTION_FAILED"
TEXT_TOO_LONG = "TEXT_TOO_LONG"
STALE_ELEMENT = "stale element reference"
KEYS_PER_SECOND = 1000  # WebDriverAgent'ın üst sınırı; ölçülen hız saniyede ~500 harf, silme ~100
TEXT_AFTER_LIMIT = 4096
ROTATION_SETTLE_S = 1.0
FOCUS_SETTLE_S = 0.3  # bu süreden sonra yeri doğrulanamayan odak da kabul edilir
FOCUS_POLL_S = 0.05
HOME_SETTLE_S = 1.0  # ana ekrana dönüş animasyonu
HOME_WAIT_S = 10.0  # yavaş Mac'te uygulama 1 sn sonra hâlâ önde görünebiliyor
HOME_POLL_S = 0.25
MAX_RAPID_TAPS = 100


class Host(Protocol):
    """Aksiyonların sürücüden kullandıkları."""

    wda: w.WdaClient
    back_button: Bounds | None
    bar_bottom: int
    keyboard: bool
    max_text_chars: int

    def screen_size(self) -> tuple[int, int]: ...
    def now(self) -> float: ...
    def sleep(self, seconds: float) -> None: ...
    def launch(self) -> None: ...
    def foreground(self) -> dict[str, Any]: ...
    def open_url(self, url: str) -> dict[str, Any]: ...
    def reset_app_state(self, level: ResetLevel) -> None: ...


class Refused(Exception):
    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        self.code = code


class InputPerformer:
    def __init__(self, host: Host) -> None:
        self.host = host
        self._return_sent = False  # açık klavyede bir önceki geri adımı "Return" idi
        self.handlers: dict[ActionType, Callable[[Action, ScreenState], dict[str, Any]]] = {
            ActionType.TAP: self._tap,
            ActionType.LONG_PRESS: self._long_press,
            ActionType.RAPID_TAP: self._rapid_tap,
            ActionType.INPUT_TEXT: self._input_text,
            ActionType.CLEAR_TEXT: self._clear_text,
            ActionType.SWIPE: self._swipe,
            ActionType.SCROLL: self._scroll,
            ActionType.BACK: self._back,
            ActionType.ROTATE: self._rotate,
            ActionType.BACKGROUND: self._background,
            ActionType.FOREGROUND: lambda a, s: {"achieved": self.host.foreground()},
            ActionType.LAUNCH: self._launch,
            ActionType.RESET: self._reset,
            ActionType.WAIT: self._wait,
            ActionType.OPEN_DEEP_LINK: self._deep_link,
        }

    def perform(self, action: Action, screen: ScreenState) -> ActionResult:
        started = self.host.now()
        extra: dict[str, Any] = {}
        code: str | None = None
        detail: str | None = None
        if action.type is not ActionType.BACK:
            self._return_sent = False
        handler = self.handlers.get(action.type)
        if handler is None:
            code = UNSUPPORTED
        else:
            try:
                extra = handler(action, screen)
            except Refused as exc:
                code, detail = exc.code, str(exc)
            except (AegisError, ValueError, TypeError) as exc:
                code, detail = ACTION_FAILED, f"{type(exc).__name__}: {exc}"[:500]
        return ActionResult(
            action_id=action.action_id,
            ok=code is None,
            error_code=code,
            error_detail=detail,
            started_at=started,
            ended_at=self.host.now(),
            **extra,
        )

    # ------------------------------------------------------------ dokunma
    def _resolve(self, action: Action, screen: ScreenState) -> tuple[Resolution, dict[str, Any]]:
        found = LocatorResolver.resolve(action.target, screen) if action.target is not None else None
        if found is None:
            raise Refused(ELEMENT_NOT_FOUND, "aksiyonun hedefi yok ya da ekranda bulunamadı")
        return found, {"resolved_bounds": found.bounds, "resolved_by": found.resolved_by}

    def _tap(self, action: Action, screen: ScreenState) -> dict[str, Any]:
        found, extra = self._resolve(action, screen)
        tapped = time.monotonic()
        self.host.wda.tap(*found.bounds.center)
        delay = action.params.get("rotate_after_ms")
        if delay is not None:
            time.sleep(max(0.0, float(delay) / 1000 - (time.monotonic() - tapped)))
            issued = round((time.monotonic() - tapped) * 1000)
            extra["achieved"] = {"rotate_after_ms": issued, "orientation": self._rotate_to("")}
        return extra

    def _long_press(self, action: Action, screen: ScreenState) -> dict[str, Any]:
        found, extra = self._resolve(action, screen)
        hold = round(float(action.params.get("duration_s", 0.8)) * 1000)
        self.host.wda.gesture([w.move(*found.bounds.center), w.DOWN, w.pause(hold), w.UP])
        return extra

    def _rapid_tap(self, action: Action, screen: ScreenState) -> dict[str, Any]:
        """Tek istekte gönderilir; aralıkları WebDriverAgent tutar. Yalnızca toplam süre ölçülebilir."""
        found, extra = self._resolve(action, screen)
        count = max(1, min(int(action.params.get("count", 20)), MAX_RAPID_TAPS))
        interval = int(action.params.get("interval_ms", 50))
        press = max(5, min(20, interval // 2))
        steps = [w.move(*found.bounds.center)]
        for _ in range(count):
            steps += [w.DOWN, w.pause(press), w.UP, w.pause(max(0, interval - press))]
        started = time.monotonic()
        self.host.wda.gesture(steps, timeout_s=60 + count * interval / 1000)
        extra["achieved"] = {
            "count": count,
            "target_interval_ms": interval,
            "total_ms": round((time.monotonic() - started) * 1000),
            "method": "w3c_sequence",
        }
        return extra

    # ------------------------------------------------------------ metin
    def _focus(self, action: Action, screen: ScreenState) -> tuple[str, Resolution, dict[str, Any]]:
        found, extra = self._resolve(action, screen)
        for _ in range(2):
            self.host.wda.tap(*found.bounds.center)
            element = self._focused_in(found.bounds, screen)
            if element is not None:
                return element, found, extra
            self._tap_blank(screen)  # açık klavye alanı örtüyor olabilir
        raise DriverError("dokunulan alan odaklanmadı")

    def _focused_in(self, target: Bounds, screen: ScreenState) -> str | None:
        """Odak hedefin üstündeyse hemen döner: metin, odağını henüz bırakmamış önceki alana yazılmaz.
        Yeri uymayan odak (ör. metin alanını içeren satıra dokunuldu) ancak bekleme dolunca ve ekrandaki
        başka bir alanın üstünde değilse kabul edilir."""
        others = [e.bounds for e in screen.elements if e.editable and e.bounds != target]
        deadline = self.host.now() + FOCUS_SETTLE_S
        while True:
            settled = self.host.now() >= deadline
            element = self.host.wda.focused()
            if element is not None:
                box = self.host.wda.element_bounds(element)
                if box is not None and _holds(box, target.center):
                    return element
                if settled and not (box is not None and any(_holds(other, box.center) for other in others)):
                    return element
            if settled:
                return None
            self.host.sleep(FOCUS_POLL_S)

    def _input_text(self, action: Action, screen: ScreenState) -> dict[str, Any]:
        payload = action.payload or ""
        if len(payload) > self.host.max_text_chars:
            raise Refused(TEXT_TOO_LONG, f"{len(payload)} karakter > {self.host.max_text_chars}")
        element, found, extra = self._focus(action, screen)
        self._clear(element, found)
        if payload:
            self.host.wda.post(
                f"/element/{element}/value",
                {"value": list(payload), "frequency": KEYS_PER_SECOND},
                timeout_s=30 + len(payload) / 20,
            )
        extra["achieved"] = {"method": "keys", "length": len(payload)}
        field = found.element
        if field is None or not field.password:  # parola alanı yalnızca nokta gösterir
            try:
                value = self.host.wda.get(f"/element/{element}/attribute/value")
            except w.WdaError as exc:
                if "\n" not in payload or exc.code != STALE_ELEMENT:
                    raise
                # Tek satırlık alanda satır sonu "Return"dür: metin yazıldı, alan odağı bırakıp kapandı.
                extra["achieved"]["field_closed"] = True
                self._tap_blank(screen)
                return extra
            text = "" if value is None else str(value)
            if not payload and field is not None and text == field.hint:
                text = ""  # boş alan ipucunu değer olarak bildirir
            extra["achieved"]["text_after_length"] = len(text)
            extra["text_after"] = text[:TEXT_AFTER_LIMIT]
        self._tap_blank(screen)
        return extra

    def _clear_text(self, action: Action, screen: ScreenState) -> dict[str, Any]:
        element, found, extra = self._focus(action, screen)
        self._clear(element, found)
        self._tap_blank(screen)
        return extra

    def _clear(self, element: str, found: Resolution) -> None:
        length = len(found.element.text) if found.element is not None else 0
        self.host.wda.post(f"/element/{element}/clear", timeout_s=60 + length / 20)

    def _tap_blank(self, screen: ScreenState) -> None:
        """Klavyeyi kapatmak için boş bir yere dokunur (çoğu uygulama böyle kapatır); gezinme çubuğuna
        dokunmak kapatmaz. Kapanmazsa klavyenin altındaki öğeler ağaçta görünmez; `BACK` önce "Return" ile
        kapatmayı dener."""
        width, height = self.host.screen_size()
        taken = [e.bounds for e in screen.elements if e.clickable or e.editable or e.checkable]
        x = width // 2
        for y in range(max(height // 12, self.host.bar_bottom + 6), height // 2, 12):
            if not any(b.x1 <= x <= b.x2 and b.y1 - 6 <= y <= b.y2 + 6 for b in taken):
                self.host.wda.tap(x, y)
                return

    # ------------------------------------------------------------ kaydırma
    def _swipe(self, action: Action, screen: ScreenState) -> dict[str, Any]:
        params = action.params
        if all(k in params for k in ("x1", "y1", "x2", "y2")):
            points = (int(params["x1"]), int(params["y1"]), int(params["x2"]), int(params["y2"]))
        else:
            points = swipe_points(self._whole(), str(params.get("direction", "up")))
        return {"achieved": self._drag(points, float(params.get("duration_s", 0.3)))}

    def _scroll(self, action: Action, screen: ScreenState) -> dict[str, Any]:
        region = self._whole()
        extra: dict[str, Any] = {}
        if action.target is not None:
            found, extra = self._resolve(action, screen)
            region = found.bounds
        finger = FINGER.get(str(action.params.get("direction", "forward")), "down")
        return {**extra, "achieved": self._drag(swipe_points(region, finger), 0.3)}

    def _whole(self) -> Bounds:
        width, height = self.host.screen_size()
        return Bounds(x1=0, y1=0, x2=width, y2=height)

    def _drag(self, points: tuple[int, int, int, int], duration_s: float) -> dict[str, Any]:
        x1, y1, x2, y2 = points
        self.host.wda.gesture([w.move(x1, y1), w.DOWN, w.move(x2, y2, round(duration_s * 1000)), w.UP])
        return {"points": list(points)}

    # ------------------------------------------------------------ gezinme ve sistem
    def _back(self, action: Action, screen: ScreenState) -> dict[str, Any]:
        """iOS'ta geri tuşu yoktur: açık klavyede "Return", sonra gezinme çubuğundaki geri düğmesi, o da
        yoksa sol kenardan çekme."""
        count = max(1, min(int(action.params.get("count", 1)), 20))
        if self.host.keyboard and count == 1 and not self._return_sent:
            self._return_sent = True
            self.host.wda.post("/wda/keys", {"value": ["\n"]})
            return {"achieved": {"method": "return_key", "count": 1}}
        self._return_sent = False
        button = self.host.back_button if screen.is_target_app else None
        if button is not None:
            interval = int(action.params.get("interval_ms", 100))
            steps = [w.move(*button.center)]
            for _ in range(count):
                steps += [w.DOWN, w.pause(10), w.UP, w.pause(max(0, interval - 10))]
            self.host.wda.gesture(steps)
            return {"achieved": {"method": "back_button", "count": count}}
        width, height = self.host.screen_size()
        for _ in range(count):
            self._drag((1, height // 2, round(width * 0.8), height // 2), 0.25)
        return {"achieved": {"method": "edge_swipe", "count": count}}

    def _rotate(self, action: Action, screen: ScreenState) -> dict[str, Any]:
        return {"achieved": {"orientation": self._rotate_to(str(action.params.get("orientation") or ""))}}

    def _rotate_to(self, wanted: str) -> str:
        width, height = self.host.screen_size()
        landscape = wanted[0] in "lr" if wanted else width <= height
        name = "LANDSCAPE" if landscape else "PORTRAIT"
        self.host.wda.post("/orientation", {"orientation": name})
        self.host.sleep(ROTATION_SETTLE_S)
        return name.lower()

    def _background(self, action: Action, screen: ScreenState) -> dict[str, Any]:
        before, _ = self.host.wda.active_app()
        self.host.wda.request("POST", "/wda/homescreen", {})
        duration = int(action.params.get("duration_ms", 0))
        self.host.sleep(max(HOME_SETTLE_S, duration / 1000))
        deadline = self.host.now() + HOME_WAIT_S
        while self.host.wda.active_app()[0] == before != w.SPRINGBOARD and self.host.now() < deadline:
            self.host.sleep(HOME_POLL_S)
        return {"achieved": {"duration_ms": duration}}

    def _launch(self, action: Action, screen: ScreenState) -> dict[str, Any]:
        self.host.launch()
        return {}

    def _reset(self, action: Action, screen: ScreenState) -> dict[str, Any]:
        self.host.reset_app_state(ResetLevel(action.params.get("level", "restart")))
        return {}

    def _wait(self, action: Action, screen: ScreenState) -> dict[str, Any]:
        self.host.sleep(float(action.params.get("ms", 1000)) / 1000)
        return {}

    def _deep_link(self, action: Action, screen: ScreenState) -> dict[str, Any]:
        if not action.payload:
            raise DriverError("açılacak adres yok")
        url = padded_uri(action.payload, int(action.params.get("pad") or 0))
        return {"achieved": self.host.open_url(url)}


def _holds(box: Bounds, point: tuple[int, int]) -> bool:
    x, y = point
    return box.x1 <= x <= box.x2 and box.y1 <= y <= box.y2


# İçeriğin görülmek istenen yanı → parmağın gittiği yön; kalanı (geri, yukarı) parmak aşağı.
FINGER = {"forward": "up", "down": "up", "right": "left", "left": "right"}


def swipe_points(region: Bounds, direction: str) -> tuple[int, int, int, int]:
    """Bölgenin %80'i boyunca; `up` = parmak yukarı (içerik aşağı kayar)."""
    cx, cy = region.center
    dx, dy = round((region.x2 - region.x1) * 0.4), round((region.y2 - region.y1) * 0.4)
    ends = {
        "down": (cx, cy - dy, cx, cy + dy),
        "left": (cx + dx, cy, cx - dx, cy),
        "right": (cx - dx, cy, cx + dx, cy),
    }
    return ends.get(direction, (cx, cy + dy, cx, cy - dy))
