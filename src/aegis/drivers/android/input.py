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
from xml.sax.saxutils import quoteattr

from aegis.core.clock import Clock
from aegis.core.config import AndroidInputConfig
from aegis.core.errors import AegisError, DriverError, NotLaunchable
from aegis.core.intents import IntentExtra, padded_uri
from aegis.core.models import (
    TRIM_LEVEL_SPENT,
    Action,
    ActionResult,
    ActionType,
    Bounds,
    ScreenState,
    UIElement,
)
from aegis.drivers.android.adb import AdbClient
from aegis.drivers.android.components import ComponentError, ComponentLauncher
from aegis.drivers.android.device_state import DeviceStateGuard
from aegis.drivers.android.input_type import describe, is_filtered, parse_input_type
from aegis.drivers.android.saves import SaveWatch
from aegis.drivers.base import UNSUPPORTED
from aegis.drivers.locator import LocatorResolver as LocatorResolver
from aegis.drivers.locator import Resolution as Resolution

ELEMENT_NOT_FOUND = "ELEMENT_NOT_FOUND"
GONE_TIMEOUT_S = 3.0  # az önce görülen metin alanının yeniden belirmesi (ör. döndürme) için bekleme
ACTION_FAILED = "ACTION_FAILED"
TARGET_IN_FOREGROUND = "TARGET_IN_FOREGROUND"  # kill_background: hedef önde → öldürülmez
RECENTS_SETTLE_S = 1.0
RESTORE_WAIT_S = 4.0
KILL_WAIT_S = 2.0
INPUT_TYPE_TRIES = 2  # odak klavyeye geç bildirilebilir
# Başlatıcının gönderdiği intent: eylem + kategori (-n ile birlikte bileşen yine açıkça seçilir).
LAUNCHER_INTENT = ("-a", "android.intent.action.MAIN", "-c", "android.intent.category.LAUNCHER")
# `am start` hiçbir şey açmadı: görevin üstünde başka uygulamanın ekranı (ör. VPN onayı) varsa ölü hedef
# yerine o ekran öne gelir (ADR 0066).
_NOT_STARTED = "Activity not started"
_PROC_START = re.compile(
    r"am_proc_start: \[\d+,(?P<pid>\d+),\d+,(?P<pkg>[^,]+),(?P<why>[^,]*),\{(?P<comp>[^}]*)\}"
)
TEXT_AFTER_LIMIT = 4096
ROTATION_SETTLE_S = 0.8
# Kaydırma `SCROLL_S` sürsün istenir. uiautomator'da adım 5 ms sayılır, ama her adım ekranın çizimini bekler:
# GitHub'daki emülatörde ~35 ms, 60 adımlık "0,3 sn" kaydırma 2,1 sn sürüyordu. Adım sayısı ölçülen hıza uyar.
SCROLL_S = 0.3
NOMINAL_STEP_S = 0.005
SCROLL_STEPS_MIN, SCROLL_STEPS_MAX = 10, 60
# Art arda dokunuş/tuş cihazın kabuğunda atılır (ADR 0021 eki): u2 ~300 ms, `cmd input` ~80 ms sürüyor.
# Android 11'de `cmd input` 0 döner ama hiçbir şey yapmaz, `input` ise ~570 ms sürer: orada u2 kalır.
# Zaman yalnız gerçekleşen girişten sonra yazılır; ilk giriş yapılamazsa hiç zaman yoktur ve u2 yolu denenir.
# Başarılı giriş çıktı yazmaz. "1${x#*.}": baştaki sıfır sekizlik sayılmasın.
_BURST = """[ "$(getprop ro.build.version.sdk)" -ge 31 ] && [ -n "$EPOCHREALTIME" ] || exit 9
i=0
while [ $i -lt {count} ]; do
t=$EPOCHREALTIME
r=$(cmd input {gesture} 2>&1) && [ -z "$r" ] || exit 8
echo T$t
i=$((i+1))
n=$EPOCHREALTIME
w=$(({interval_ms} - (${{n%.*}}-${{t%.*}})*1000 - (1${{n#*.}}-1${{t#*.}})/1000))
[ $w -gt 0 ] && usleep $((w*1000))
done
exit 0"""
_BURST_STAMP = re.compile(r"^T(\d+\.\d+)\s*$", re.MULTILINE)
BURST_TIMEOUT_S = 30.0  # aralıkların toplamına eklenir
_TOTAL_TIME = re.compile(r"^TotalTime:\s*(\d+)", re.MULTILINE)
_LAUNCH_STATE = re.compile(r"^LaunchState:\s*(COLD|WARM|HOT)\s*$", re.MULTILINE)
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
    "recent": "recent",
    "app_switch": "recent",
    "dpad_down": "down",
    "dpad_left": "left",
}
_KEYCODES = {
    "recent": "KEYCODE_APP_SWITCH",
    "back": "KEYCODE_BACK",
    "home": "KEYCODE_HOME",
    "enter": "KEYCODE_ENTER",
    "tab": "KEYCODE_TAB",
    "del": "KEYCODE_DEL",
    "menu": "KEYCODE_MENU",
    "search": "KEYCODE_SEARCH",
    "space": "KEYCODE_SPACE",
    "escape": "KEYCODE_ESCAPE",
    "down": "KEYCODE_DPAD_DOWN",
    "left": "KEYCODE_DPAD_LEFT",
    "volume_up": "KEYCODE_VOLUME_UP",
    "volume_down": "KEYCODE_VOLUME_DOWN",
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


# ---------------------------------------------------------------- locator çözümleme (drivers/locator.py)


_EXCEPTION = re.compile(r"(?:Caused by: )?[\w.$]+\.\w*(?:Exception|Error)\b")
# Android'in bellek bildirimi seviyeleri, hafiften ağıra. Süreç, aldığından ağır olmayanı yeniden almaz.
_TRIM_LEVELS = ("RUNNING_MODERATE", "RUNNING_LOW", "RUNNING_CRITICAL")


def _reason(output: str) -> str:
    """Hatanın nedeni: varsa istisna satırı (çıktının sonu yalnızca çağrı yığınıdır)."""
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    # "Exception occurred while executing" başlığı neden değildir.
    named = next((line for line in lines if _EXCEPTION.match(line)), None)
    return (named or next((line for line in lines if "Exception" in line), " ".join(lines)[-200:]))[:300]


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


def _digits(text: str) -> bool:
    return text.isascii() and (text.isdigit() or not text)


def _field_key(element: UIElement, window: str) -> tuple[str, str]:
    return window, element.locator.resource_id or element.locator.structural_path or ""


# ---------------------------------------------------------------- performer
class U2Input(Protocol):
    def click(self, x: int | float, y: int | float) -> Any: ...
    def long_click(self, x: int | float, y: int | float, duration: float = ...) -> Any: ...
    def swipe(
        self,
        fx: int | float,
        fy: int | float,
        tx: int | float,
        ty: int | float,
        duration: float | None = ...,
        steps: int | None = ...,
    ) -> Any: ...
    def press(self, key: int | str) -> Any: ...
    def set_orientation(self, value: str) -> Any: ...
    def send_keys(self, text: str, clear: bool = ...) -> Any: ...
    def clear_text(self) -> Any: ...
    def dump_hierarchy(
        self, compressed: bool = ..., pretty: bool = ..., max_depth: int | None = ...
    ) -> str: ...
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
        current_app: Callable[[], tuple[str, str]] | None = None,
        on_tool_kill: Callable[[], None] | None = None,
        before_kill: Callable[[tuple[int, ...]], None] | None = None,
        save_watch: Callable[[], SaveWatch | None] | None = None,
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
        self.current_app = current_app
        self._step_s = NOMINAL_STEP_S  # bir kaydırma adımının ölçülen süresi
        self.save_watch = save_watch  # süreç ölümünde bozulan kayıt dosyası (ADR 0060)
        self._saves: SaveWatch | None = None  # süren senaryonunki
        self._input_types: dict[tuple[str, str], int | None] = {}  # (ekran, alan) → klavye türü (ADR 0105)
        self.changed_settings: set[str] = set()  # değiştirilmiş, henüz geri alınmamış sistem ayarları
        self.before_kill = before_kill  # arka plandaki süreç öldürülmeden önce kanıt toplanır
        self.on_tool_kill = on_tool_kill  # süreç ölümü bulgu sayılmasın diye PID'ler önceden işaretlenir
        self.handlers: dict[ActionType, Callable[[Action, ScreenState], dict[str, Any]]] = {
            ActionType.TAP: self._tap,
            ActionType.LONG_PRESS: self._long_press,
            ActionType.INPUT_TEXT: self._input_text,
            ActionType.CLEAR_TEXT: self._clear_text,
            ActionType.SWIPE: self._swipe,
            ActionType.SCROLL: self._scroll,
            ActionType.BACK: self._back,
            ActionType.KEY: lambda a, s: self._key(str(a.params.get("key") or a.payload or "enter")),
            ActionType.ROTATE: self._rotate,
            ActionType.BACKGROUND: self._background,
            ActionType.FOREGROUND: self._foreground,
            ActionType.RAPID_TAP: self._rapid_tap,
            ActionType.LAUNCH: lambda a, s: self.launch(),
            ActionType.WAIT: self._wait,
            ActionType.OPEN_DEEP_LINK: self._deep_link,
            ActionType.START_COMPONENT: self._start_component,
            ActionType.RESET: self._reset,
            ActionType.SYSTEM: self._system,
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
        except _Refused as exc:
            return self._result(action, started, ok=False, error_code=exc.code, error_detail=exc.detail)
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
        tapped = time.perf_counter()
        try:
            self.d.click(x, y)
        except Exception:
            self.adb.shell("input", "tap", str(x), str(y))
        extra = self._resolved(found)
        if action.params.get("rotate_after_ms") is not None:
            extra["achieved"] = self._rotate_after(tapped, float(action.params["rotate_after_ms"]), screen)
        return extra

    def _rotate_after(self, tapped: float, delay_ms: float, screen: ScreenState) -> dict[str, Any]:
        """İşlem sırasında döndürme (TDD-1 §9): dokunuştan `delay_ms` sonra; gerçekleşen gecikme ölçülür."""
        remaining = delay_ms / 1000 - (time.perf_counter() - tapped)
        if remaining > 0:
            time.sleep(remaining)
        issued = (time.perf_counter() - tapped) * 1000
        rotated = self._rotate_to("")
        return {
            "rotate_after_ms": round(issued),
            "target_rotate_after_ms": round(delay_ms),
            "orientation": rotated["orientation"],
            "method": rotated["method"],
        }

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
        interval_ms = int(action.params.get("interval_ms", 50))
        achieved = self._burst(f"tap {x} {y}", count, interval_ms, lambda: self.d.click(x, y))
        return {**self._resolved(found), "achieved": achieved}

    def _burst(
        self, gesture: str, count: int, interval_ms: int, fallback: Callable[[], object]
    ) -> dict[str, Any]:
        """Aynı girişi art arda yapar; önce cihazın kabuğunda, olmazsa u2 ile tek tek."""
        script = _BURST.format(count=count, gesture=gesture, interval_ms=interval_ms)
        timeout_s = BURST_TIMEOUT_S + count * interval_ms / 1000
        out = self.adb.shell("sh", "-c", script, timeout_s=timeout_s, check=False)
        stamps = [float(t) for t in _BURST_STAMP.findall(out.stdout)]
        method = "device_shell"
        if not stamps:
            method = "u2_loop"
            for _ in range(count):
                stamps.append(time.perf_counter())
                fallback()
                remaining = interval_ms / 1000 - (time.perf_counter() - stamps[-1])
                if remaining > 0:
                    time.sleep(remaining)
        intervals = [round((b - a) * 1000) for a, b in itertools.pairwise(stamps)]
        return {
            "count": len(stamps),
            "target_interval_ms": interval_ms,
            "intervals_ms": intervals,
            "mean_interval_ms": round(sum(intervals) / len(intervals), 1) if intervals else None,
            "method": method,
        }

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
            self._require_present(found)
        x, y = found.bounds.center
        self.d.click(x, y)
        self.clock.sleep(0.15)
        focused = self.d(focused=True, packageName=self.app.package)
        return focused if focused.exists else None  # yoksa beklemeden IME yedeğine

    def _require_present(self, found: Resolution) -> None:
        """Alan ekrandan gittiyse yedek yollar denenmez: yeni ekranın başka bir yerine dokunup yazarlardı.

        Seçici var olan alanı da bulamayabilir (WebView), bu yüzden güncel ağaca bakılır. Ölçüldü: "Kaydet"
        düzenleyiciyi 1,5 sn sonra kapatıyor; araya giren giriş 25 sn sürüyor, "başarılı" görünüyordu."""
        rid = found.element.locator.resource_id if found.element is not None else None
        if not rid:
            return
        try:
            tree = self.d.dump_hierarchy(compressed=False, pretty=False)
        except Exception:
            return  # bilinmiyor: yedek yol denenir
        if f"resource-id={quoteattr(rid)}" not in tree:
            raise _NotFound(f"metin alanı ekrandan kalktı: {rid}")

    def _input_text(self, action: Action, screen: ScreenState) -> dict[str, Any]:
        payload = action.payload or ""
        found = self._resolve(action, screen)
        target = self._text_target(found, screen)
        input_type = self._input_type(found, target, screen, payload)
        if is_filtered(input_type) and not _digits(payload):
            # `set_text` Android'in süzgecini atlar, sayı alanına kullanıcının giremeyeceği harfleri koyardı.
            method = "keyboard"
            try:
                if target is not None:
                    target.click(timeout=GONE_TIMEOUT_S)
            except Exception:
                self._require_present(found)
            self._type_keys(found, payload)
        else:
            method = "set_text"
            try:
                if target is None:
                    raise LookupError("odaklı metin alanı yok")
                target.set_text(payload, timeout=GONE_TIMEOUT_S)
            except Exception:
                if target is not None:  # None: ağaca az önce bakıldı
                    self._require_present(found)
                method = "send_keys"
                self._type_keys(found, payload)
        text_after: str | None = None
        if target is not None:
            try:
                text_after = str(target.get_text(timeout=1) or "")  # ekran kapandıysa beklenmez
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
        if input_type is not None and (name := describe(input_type)):
            extra["achieved"]["input_type"] = name
        return extra

    def _type_keys(self, found: Resolution, payload: str) -> None:
        """Alana dokunur, metni klavye yolundan (IME) yazar."""
        if self.on_ime_needed:
            self.on_ime_needed()  # IME değişikliği önce guard'a yazılır
        x, y = found.bounds.center
        self.d.click(x, y)
        self.d.clear_text()
        chunk = self.cfg.long_text_chunk
        for start in range(0, len(payload), chunk):
            self.d.send_keys(payload[start : start + chunk], clear=False)

    def _input_type(
        self, found: Resolution, target: Any | None, screen: ScreenState, payload: str
    ) -> int | None:
        """Alanın klavye türü. Öğrenmek için alana bir kez dokunulur; yalnız rakamda gerek yoktur.

        Yatayda klavye bütün ekranı kaplayıp alanı gizleyebilir: orada bilinmeyen tür sorulmaz."""
        if found.element is None or target is None:
            return None
        key = _field_key(found.element, screen.window_name)
        if key in self._input_types:
            return self._input_types[key]
        if _digits(payload) or self.screen_size[0] > self.screen_size[1]:
            return None
        rid = found.element.locator.resource_id
        if rid:  # kimliksiz alana `_text_target` zaten dokundu
            try:
                target.click(timeout=GONE_TIMEOUT_S)  # koordinatla değil: alan gittiyse başka yere dokunulmaz
            except Exception:
                return None
        value: int | None = None
        for _ in range(INPUT_TYPE_TRIES):
            self.clock.sleep(0.15)
            out = self.adb.query("dumpsys", "input_method", check=False, timeout_s=10).stdout
            value = parse_input_type(out, rid)
            if value is not None:
                break
        self._input_types[key] = value
        return value

    def with_input_types(self, elements: tuple[UIElement, ...], window: str) -> tuple[UIElement, ...]:
        """Türü öğrenilmiş alanlara `input_type` ekler: motor o alana uygun değer seçer."""
        if not any(self._input_types.values()):
            return elements
        out = []
        for e in elements:
            value = self._input_types.get(_field_key(e, window)) if e.editable else None
            name = describe(value) if value is not None else None
            out.append(
                e.model_copy(update={"attributes": {**e.attributes, "input_type": name}}) if name else e
            )
        return tuple(out)

    def _clear_text(self, action: Action, screen: ScreenState) -> dict[str, Any]:
        found = self._resolve(action, screen)
        try:
            target = self._text_target(found, screen)
            if target is None:
                raise LookupError("odaklı metin alanı yok")
            target.clear_text(timeout=GONE_TIMEOUT_S)
        except _NotFound:
            raise
        except Exception:
            self._require_present(found)
            x, y = found.bounds.center
            self.d.click(x, y)
            self.adb.shell("input", "keyevent", "KEYCODE_MOVE_END")
            self.adb.shell("input", "keyevent", *(["KEYCODE_DEL"] * 64))
        return self._resolved(found)

    def hide_keyboard(self) -> bool:
        """Klavye açıksa BACK. (u2 `hide_keyboard` cihazın IME'sini değiştirdiği için kullanılmaz.)"""
        out = self.adb.query("dumpsys", "input_method", check=False, timeout_s=10).stdout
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
            self._drag(points, duration)
        except Exception:
            self.adb.shell("input", "swipe", *(str(p) for p in points), str(int(duration * 1000)))
        return {"achieved": {"points": list(points)}}

    def _scroll(self, action: Action, screen: ScreenState) -> dict[str, Any]:
        if action.target is not None:
            found = self._resolve(action, screen)
            region, extra = found.bounds, self._resolved(found)
        else:
            region, extra = Bounds(x1=0, y1=0, x2=self.screen_size[0], y2=self.screen_size[1]), {}
        points = _swipe_points(region, FINGER.get(str(action.params.get("direction", "forward")), "down"))
        points = _above_home_gesture(points, self.screen_size)
        self._drag(points, SCROLL_S)
        return {**extra, "achieved": {"points": list(points)}}

    def _drag(self, points: tuple[int, int, int, int], duration_s: float) -> None:
        """Parmağı istenen sürede kaydırır; adım sayısı cihazın ölçülen hızına uyar."""
        most = max(SCROLL_STEPS_MAX, round(duration_s / NOMINAL_STEP_S))
        steps = max(SCROLL_STEPS_MIN, min(most, round(duration_s / self._step_s)))
        started = self.clock.now()
        self.d.swipe(*points, steps=steps)
        self._step_s = max(NOMINAL_STEP_S, (self.clock.now() - started) / steps)

    # ------------------------------------------------------------ tuşlar ve sistem
    def _back(self, action: Action, screen: ScreenState) -> dict[str, Any]:
        count = int(action.params.get("count", 1))
        if count <= 1:
            return self._key("back")
        interval_ms = int(action.params.get("interval_ms", 100))
        achieved = self._burst("keyevent KEYCODE_BACK", count, interval_ms, lambda: self._key("back"))
        return {"achieved": achieved}

    def _background(self, action: Action, screen: ScreenState) -> dict[str, Any]:
        self._saves = None
        if self.save_watch is not None and action.params.get("stress") == "process_death":
            self._saves = self.save_watch()
            if self._saves is not None:
                self._saves.app_running()
        self._key("home")
        duration_ms = int(action.params.get("duration_ms", 0))
        if duration_ms:
            self.clock.sleep(duration_ms / 1000)
        return {"achieved": {"duration_ms": duration_ms}}

    def _system(self, action: Action, screen: ScreenState) -> dict[str, Any]:
        command = str(action.params.get("command") or "")
        if command == "trim_memory":
            level = str(action.params.get("level") or "RUNNING_CRITICAL").upper()
            out = self.adb.shell("am", "send-trim-memory", self.app.package, level, check=False)
            spent = _TRIM_LEVELS[: _TRIM_LEVELS.index(level) + 1] if level in _TRIM_LEVELS else (level,)
            if "trim level than current" in out.output:
                raise _Refused(TRIM_LEVEL_SPENT, f"süreç {level} ya da daha ağırını zaten aldı")
            if out.rc != 0 or "Error" in out.output:
                raise DriverError(f"send-trim-memory başarısız: {_reason(out.output)}")
            return {"achieved": {"level": level, "spent_levels": list(spent)}}
        if command == "kill_background":
            return self._kill_background()
        if command == "change_setting":
            return self._change_setting(str(action.params.get("setting")), bool(action.params.get("restore")))
        raise DriverError(f"bilinmeyen sistem komutu: {command or '?'}")

    def _change_setting(self, setting: str, restore: bool) -> dict[str, Any]:
        if self.guard is None:
            raise DriverError("ayar değiştirilemez: guard yok")
        if not restore:
            self.changed_settings.add(setting)  # komut yarıda kalsa da geri alınsın
        value = self.guard.change_setting(setting, restore)
        if restore:
            self.changed_settings.discard(setting)
        return {"achieved": {"setting": setting, "value": value, "restored": restore}}

    def restore_settings(self) -> None:
        """Yarım kalan ayar senaryosu: uygulama yeniden başlatılmadan önce sistem ayarları geri alınır."""
        for setting in sorted(self.changed_settings):
            self._change_setting(setting, restore=True)

    def _kill_background(self) -> dict[str, Any]:
        """TDD-2 §10 adım 3: `am kill` yalnızca hedef ARKA PLANDAYKEN (görev korunur). Önde ise hiç
        çağrılmaz. PID'ler önce araç kaynaklı ölüm olarak işaretlenir (STAB-DEATH-001 değil)."""
        if self.current_app is None:
            raise DriverError("ön plan okunamıyor: kill_background desteklenmiyor")
        foreground, _ = self.current_app()
        if foreground == self.app.package:
            raise _Refused(TARGET_IN_FOREGROUND, "hedef önde: yalnızca arka plandaki süreç öldürülür")
        pids = self._pids()
        if not pids:
            return {"achieved": {"killed": False, "reason": "not_running", "foreground": foreground}}
        if self.before_kill is not None:
            self.before_kill(pids)
        if self.on_tool_kill is not None:
            self.on_tool_kill()
        self.adb.shell("am", "kill", self.app.package, check=False)
        deadline = self.clock.now() + KILL_WAIT_S
        alive = self._pids()
        while alive and self.clock.now() < deadline:
            self.clock.sleep(0.2)
            alive = self._pids()
        if self._saves is not None and not alive:
            self._saves.app_killed()
        return {"achieved": {"killed": not alive, "pids": list(pids), "foreground": foreground}}

    def _pids(self) -> tuple[int, ...]:
        out = self.adb.query("pidof", self.app.package, check=False, timeout_s=10).stdout.split()
        return tuple(int(p) for p in out if p.isdigit())

    def _proc_starts(self) -> list[dict[str, str]]:
        out = self.adb.shell("logcat", "-d", "-b", "events", "-s", "am_proc_start", check=False, timeout_s=15)
        return [m.groupdict() for m in _PROC_START.finditer(out.stdout) if m.group("pkg") == self.app.package]

    def _from_recents(self) -> dict[str, Any] | None:
        """Son görevler → en son görev kartı (ekran ortası). Başarı: hedef öne geldi ya da yeni süreç
        başladı (geri yüklenen süreç hemen çökebilir; son görevler de başlatıcının içinde olduğundan
        ön plan adı tek başına yetmez). Yeni süreç PID ile tanınır: events tamponu doluysa yeni satır en
        eskisini iter ve satır SAYISI değişmez (uzun açık emülatör)."""
        seen = {s["pid"] for s in self._proc_starts()}
        running = set(self._pids())
        self._key("recent")
        self.clock.sleep(RECENTS_SETTLE_S)
        width, height = self.screen_size
        self.d.click(width // 2, height // 2)
        deadline = self.clock.now() + RESTORE_WAIT_S
        while True:
            fresh = [s for s in self._proc_starts() if s["pid"] not in seen]
            if fresh:
                start = fresh[-1]
                return {
                    "method": "recents",
                    "process_started": True,
                    "component": start["comp"],
                    "start_reason": start["why"],
                }
            if self.current_app is not None and self.current_app()[0] == self.app.package:
                pids = set(self._pids())
                if pids & running:
                    return {"method": "recents", "process_started": False}
                # Süreç, günlük okunduktan sonra başladı (API 30'da görüldü): satırı sonraki turda okunur.
                if pids and self.clock.now() >= deadline:
                    fresh = [s for s in self._proc_starts() if s["pid"] not in seen]
                    if fresh:
                        start = fresh[-1]
                        return {
                            "method": "recents",
                            "process_started": True,
                            "component": start["comp"],
                            "start_reason": start["why"],
                        }
                    return {"method": "recents", "process_started": True}
            if self.clock.now() >= deadline:
                return None
            self.clock.sleep(0.3)

    def _key(self, key: str) -> dict[str, Any]:
        name = _KEYS.get(key.lower(), key.lower())
        try:
            self.d.press(name)
        except Exception:
            self.adb.shell("input", "keyevent", _KEYCODES.get(name, name.upper()))
        return {}

    def _rotate(self, action: Action, screen: ScreenState) -> dict[str, Any]:
        return {"achieved": self._rotate_to(str(action.params.get("orientation") or ""))}

    def _rotate_to(self, wanted: str) -> dict[str, Any]:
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
        return {"orientation": wanted, "method": method}

    def _foreground(self, action: Action, screen: ScreenState) -> dict[str, Any]:
        out = self._to_front(action)
        saves, self._saves = self._saves, None
        if saves is not None and action.params.get("stress") == "process_death":
            damaged = saves.app_restored()
            out["achieved"]["saves_checked"] = saves.checked
            if damaged:
                out["achieved"]["damaged_saves"] = damaged
        return out

    def _to_front(self, action: Action) -> dict[str, Any]:
        method = "launcher"
        if action.params.get("via") == "recents":
            restored = self._from_recents()
            if restored is not None:
                return {"achieved": restored}
            self._key("home")  # son görevler ekranı açık kalmasın
            method = "launcher_fallback"
        result = self.adb.shell(
            "monkey", "-p", self.app.package, "-c", "android.intent.category.LAUNCHER", "1", check=False
        )
        if result.rc != 0 or "No activities found" in result.output:
            if not self.app.launcher:
                raise DriverError(f"öne getirilemedi: {result.output[-200:]}")
            self.adb.shell("am", "start", *LAUNCHER_INTENT, "-n", f"{self.app.package}/{self.app.launcher}")
        return {"achieved": {"method": method}}

    def launch(self) -> dict[str, Any]:
        """`am start -W` → TotalTime (ms); launcher yoksa monkey. Intent, başlatıcınınki gibi MAIN +
        LAUNCHER taşır: eylemsiz intent'te `getIntent().getAction()` null döner ve bunu karşılaştıran
        uygulamalar açılışta çöker (A17: iki uygulamada sahte çökme döngüsü)."""
        if self.app.launcher:
            output = self._start_launcher()
            if "Error" in output and self._launcher_moved():
                output = self._start_launcher()
            if "Error" in output:
                raise DriverError(f"başlatılamadı: {output.strip()[-300:]}")
            if _NOT_STARTED in output and not self._running():
                output = self._start_launcher("--activity-clear-task")
                if "Error" in output:
                    raise DriverError(f"başlatılamadı: {output.strip()[-300:]}")
            state_match = _LAUNCH_STATE.search(output)
            return {
                "achieved": {
                    "total_time_ms": parse_total_time(output),
                    "launch_state": state_match.group(1) if state_match else None,
                }
            }
        result = self.adb.shell(
            "monkey", "-p", self.app.package, "-c", "android.intent.category.LAUNCHER", "1", check=False
        )
        if "No activities found" in result.output:
            raise NotLaunchable(f"{self.app.package}: başlatıcı etkinliği yok")
        if result.rc != 0:
            raise DriverError(f"başlatılamadı: {result.output.strip()[-300:]}")
        return {}

    def _running(self) -> bool:
        return bool(self.adb.query("pidof", self.app.package, check=False).stdout.strip())

    def _start_launcher(self, *flags: str) -> str:
        """`am start` hatayı bazı sürümlerde stderr'e ve hata koduyla yazar: çıktının tamamı okunur."""
        component = f"{self.app.package}/{self.app.launcher}"
        out = self.adb.shell(
            "am", "start", "-W", *flags, *LAUNCHER_INTENT, "-n", component, timeout_s=60, check=False
        )
        return out.output if out.rc == 0 or "Error" in out.output else f"Error: rc {out.rc} {out.output}"

    def _launcher_moved(self) -> bool:
        """Uygulama kendi simgesini değiştirebilir: eski başlatıcı bileşeni kapanır, başkası açılır (A17 turu:
        F-Droid'in "hesap makinesi olarak gizle" ayarı). Şimdiki bileşen sistemden sorulur."""
        package = self.app.package
        out = self.adb.query(
            "cmd", "package", "query-activities", "--brief", *LAUNCHER_INTENT, package, check=False
        )
        found = re.findall(rf"^\s*{re.escape(package)}/(\S+)\s*$", out.stdout, re.MULTILINE)
        if not found or self.app.launcher in found:
            return False
        self.app = AppTarget(package, found[0])
        return True

    def _wait(self, action: Action, screen: ScreenState) -> dict[str, Any]:
        self.clock.sleep(float(action.params.get("ms", 1000)) / 1000)
        return {}

    def _deep_link(self, action: Action, screen: ScreenState) -> dict[str, Any]:
        if not action.payload:
            raise DriverError("deep link URI'si yok")
        params = action.params
        uri = padded_uri(action.payload, int(params.get("pad") or 0))
        launcher = ComponentLauncher(self.adb, self.app.package)
        try:
            achieved = launcher.open_uri(uri, tuple(params.get("categories") or ()), params.get("mime_type"))
        except ComponentError as exc:
            raise _Refused(exc.code, exc.detail) from exc
        return {"achieved": achieved}

    def _start_component(self, action: Action, screen: ScreenState) -> dict[str, Any]:
        params = action.params
        component = str(params.get("component") or action.payload or "")
        kind = str(params.get("kind", "activity"))
        if not component:
            raise DriverError("bileşen adı yok")
        extras = [IntentExtra.model_validate(e) for e in params.get("extras") or ()]
        intent_action = params.get("action")
        launcher = ComponentLauncher(self.adb, self.app.package)
        try:
            match kind:
                case "activity":
                    achieved = launcher.start_activity(
                        component,
                        intent_action,
                        tuple(params.get("categories") or ()),
                        params.get("data"),
                        params.get("mime_type"),
                        extras,
                    )
                case "service" if params.get("stop"):
                    if self.on_tool_kill is not None:
                        self.on_tool_kill()  # süreci araç kapatıyor: ölümü bulgu değil
                    achieved = launcher.stop_app()
                case "service":
                    achieved = launcher.start_service(component, intent_action, extras)
                case "provider" if params.get("op") == "read":
                    achieved = launcher.read_provider(str(params["uri"]), str(params["marker"]))
                case "provider":
                    achieved = launcher.query_provider(
                        str(params["uri"]), params.get("projection"), params.get("where")
                    )
                case "receiver":
                    achieved = launcher.send_broadcast(component, intent_action, extras)
                case _:
                    raise DriverError(f"bilinmeyen bileşen türü: {kind}")
        except ComponentError as exc:
            raise _Refused(exc.code, exc.detail) from exc
        return {"achieved": achieved}

    def _reset(self, action: Action, screen: ScreenState) -> dict[str, Any]:
        if self.on_reset is None:
            raise DriverError("sıfırlama desteklenmiyor")
        self.on_reset(action)
        return {}


class _NotFound(Exception):
    pass


class _Refused(Exception):
    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail


# İçeriğin görülmek istenen yanı → parmağın gittiği yön; kalanı (geri, yukarı) parmak aşağı.
FINGER = {"forward": "up", "down": "up", "right": "left", "left": "right"}

# Ekranın altından yukarı çekilen parmak uygulamayı kapatıp ana ekrana döner; Android bu alanı 32 dp tutar.
HOME_GESTURE_SHARE = 0.1  # kısa kenarın payı: 320 dp ve daha geniş ekranda 32 dp'yi kapsar


def _above_home_gesture(
    points: tuple[int, int, int, int], screen_size: tuple[int, int]
) -> tuple[int, int, int, int]:
    """Yukarı çekişi ana ekran hareketinin alanından yukarıda başlatır; bütünüyle o alandaysa değiştirmez."""
    x1, y1, x2, y2 = points
    lowest = screen_size[1] - int(min(screen_size) * HOME_GESTURE_SHARE)
    return (x1, lowest, x2, y2) if y2 < lowest < y1 else points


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
