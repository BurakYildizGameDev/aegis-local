"""Windows eylemlerini güvenli biçimde masaüstüne iletir."""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from itertools import pairwise
from pathlib import Path
from typing import Any

from aegis.core.clock import Clock
from aegis.core.config import WindowsSection
from aegis.core.errors import DriverError
from aegis.core.models import (
    SYSTEM_COMMANDS,
    Action,
    ActionResult,
    ActionType,
    Bounds,
    Capability,
    ElementType,
    EntryPoints,
    ResetLevel,
    ScreenState,
)
from aegis.drivers.base import UNSUPPORTED
from aegis.drivers.locator import LocatorResolver, Resolution
from aegis.drivers.windows import dialogs, keys, surface, win32
from aegis.drivers.windows.process import AppProcess, target_on_screen, window_owned
from aegis.drivers.windows.stress_ops import StressRefused, StressTarget, WinStressOps
from aegis.drivers.windows.types import RawNode
from aegis.drivers.windows.uia import UiaCallFailed, UiaClient

ELEMENT_NOT_FOUND = "ELEMENT_NOT_FOUND"
TARGET_NOT_FOREGROUND = "TARGET_NOT_FOREGROUND"
TARGET_IN_FOREGROUND = "TARGET_IN_FOREGROUND"
FILE_NOT_FOUND = "FILE_NOT_FOUND"
LAUNCH_FAILED = "LAUNCH_FAILED"
OUTSIDE_TARGET = "OUTSIDE_TARGET"
UNCOVER_SETTLE_S = 0.1  # Z-sırası değişikliği eşzamansız uygulanır
READ_POLL_S = 0.1
READ_QUIET_S = 0.5  # değer bu kadar süre değişmezse yazma bitmiştir
READ_TIMEOUT_S = 5.0
SELECT_SETTLE_S = 0.15  # Flutter seçimi eşzamansız uygular; hemen gelen harf seçimi değil imleci bulur


def _point_on_target_impl(x: int, y: int, pids: set[int]) -> bool:
    """(W9, ADR 0047 §3) Tıklanacak noktadaki en üst pencere hedef sürece mi ait?

    Fare olayı o noktadaki pencereye gider; öğe sınırları eski, ekran dışı (küçültülmüş pencerenin -32000
    koordinatları) ya da üstünde başka bir pencere (bildirim, tarayıcı, görev çubuğu) varsa tıklama başka
    uygulamaya düşer. Nokta penceresi ya da ebeveyn zincirinin kökü (başka süreçteki WebView2/UWP çocuğu)
    hedefe ait değilse eylem gönderilmez."""
    hwnd = win32.window_at(x, y)
    if not hwnd:
        return False
    if win32.window_pid(hwnd) in pids:
        return True
    root = win32.top_level(hwnd)
    info = win32.window_info(root) if root else None
    return info is not None and window_owned(info, pids)


def _visible_center(bounds: Bounds, viewport: Bounds | None) -> tuple[int, int]:
    """(W9) Öğe hedef pencereden taşıyorsa (uzun metinle genişleyen Edit, uzun bağlantı) görünür kısmın
    merkezi; pencereyle hiç kesişmiyorsa (açılır liste penceresi) öğenin kendi merkezi — noktayı sahiplik
    denetimi tartar. Kör mod ızgara hücreleri bu kurala girmez (pencere dışı hücre reddedilir)."""
    if viewport is None:
        return bounds.center
    x1, y1 = max(bounds.x1, viewport.x1), max(bounds.y1, viewport.y1)
    x2, y2 = min(bounds.x2, viewport.x2), min(bounds.y2, viewport.y2)
    if x2 <= x1 or y2 <= y1:
        return bounds.center
    return (x1 + x2) // 2, (y1 + y2) // 2


def _window_at_note(x: int, y: int) -> str:
    """Ret ayrıntısı: noktadaki pencerenin süreci ve sınıfı (teşhis için; hata yutulur)."""
    try:
        hwnd = win32.window_at(x, y)
        if not hwnd:
            return " (ekran dışı)"
        info = win32.window_info(win32.top_level(hwnd))
        return f" ({info.process_name} {info.class_name})" if info else ""
    except Exception:
        return ""


point_on_target = _point_on_target_impl  # birim testleri gerçek masaüstüne bakmasın diye yamalanır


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
        relaunch_with: Callable[[Sequence[str], int], dict[str, Any]] | None = None,
        entry_points: Callable[[], EntryPoints] | None = None,
        stress_ops: WinStressOps | None = None,
        kill_background: Callable[[], None] | None = None,
        capabilities: Callable[[], frozenset[Capability]] | None = None,
    ) -> None:
        self.proc, self.uia, self.cfg, self.clock = proc, uia, cfg, clock
        self.launch, self.reset = launch, reset
        self.on_back_close = on_back_close
        self.relaunch_with = relaunch_with
        self.entry_points = entry_points
        self.stress_ops = stress_ops
        self.kill_background = kill_background
        self.capabilities = capabilities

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
        if kind is ActionType.ROTATE:
            raise _Refused(UNSUPPORTED)
        if kind is ActionType.SYSTEM:
            return self._system(action, screen)
        if kind is ActionType.OPEN_DEEP_LINK:
            return self._open_deep_link(action)
        if kind is ActionType.START_COMPONENT:
            return self._start_component(action)
        if kind is ActionType.BACK:
            return self._back(action, screen)
        if kind is ActionType.FOREGROUND and action.params.get("via") == "recents" and not self.proc.pids():
            if self.launch is None:
                raise _Refused(UNSUPPORTED)
            self.launch()
            return {"achieved": {"method": "relaunch"}}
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
            grid = action.target is not None and action.target.class_name == "grid"
            x, y = found.bounds.center if grid else _visible_center(found.bounds, screen.viewport)
            if (
                screen.viewport is not None
                and action.target is not None
                and action.target.class_name == "grid"
            ):
                area = screen.viewport
                if not (area.x1 <= x < area.x2 and area.y1 <= y < area.y2):
                    raise _Refused(OUTSIDE_TARGET)
            self._guard_point(x, y)
            if kind is ActionType.TAP:
                win32.mouse_click(x, y)
            elif kind is ActionType.LONG_PRESS:
                win32.mouse_click(x, y, "right")
            elif kind is ActionType.RAPID_TAP:
                return self._rapid(action, found)
            elif kind is ActionType.INPUT_TEXT:
                return self._text(action, found, action.payload or "", point=(x, y))
            else:
                return self._text(action, found, "", clear=True, point=(x, y))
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
            self._guard_point(x, y)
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
            self._guard_point(x1, y1)
            self._guard_point(x2, y2)
            win32.mouse_drag(x1, y1, x2, y2, float(action.params.get("duration_s", 0.3)))
            return {"achieved": {"from": [x1, y1], "to": [x2, y2]}}
        raise _Refused(UNSUPPORTED)

    def _uncover(self, x: int, y: int) -> bool:
        """(W9b) Ön plandaki hedef pencerenin bu noktasını başka bir uygulama örtüyorsa hedef pencereyi bir
        kez üste alır; örten pencereye dokunmaz. Sonucu yine denetim söyler.

        (W10) Nokta ekranın dışında ya da görev çubuğunun altındaysa hedef pencere çalışma alanına sığdırılır.
        Öğelerin yeri değiştiği için bu eylem yine reddedilir; sonraki okumada öğe erişilebilirdir."""
        hwnd = win32.foreground_window()
        info = win32.window_info(hwnd) if hwnd else None
        if info is None or not info.visible or not window_owned(info, self.proc.pids()):
            return False
        x1, y1, x2, y2 = info.rect
        if not (x1 <= x < x2 and y1 <= y < y2):
            return False
        if win32.on_monitor(x, y):
            win32.raise_window(hwnd)
            self.clock.sleep(UNCOVER_SETTLE_S)
            if point_on_target(x, y, set(self.proc.pids())):
                return True
        if win32.fit_to_work_area(hwnd):
            self.clock.sleep(UNCOVER_SETTLE_S)
        return False

    def _guard_point(self, x: int, y: int) -> None:
        if not point_on_target(x, y, set(self.proc.pids())) and not self._uncover(x, y):
            raise _Refused(
                OUTSIDE_TARGET,
                f"({x}, {y}) noktasındaki pencere hedef uygulamaya ait değil{_window_at_note(x, y)}",
            )

    def _ensure_target(self) -> bool:
        fg = win32.foreground_window()
        info = win32.window_info(fg) if fg else None
        if info is not None and target_on_screen(info, self.proc):
            return True
        windows = self.proc.windows()
        if windows:
            win32.activate(windows[0].hwnd)
            fg = win32.foreground_window()
            info = win32.window_info(fg) if fg else None
        return bool(info is not None and target_on_screen(info, self.proc))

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
            if not self._ensure_target() or not point_on_target(*found.bounds.center, set(self.proc.pids())):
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

    def _text(
        self,
        action: Action,
        found: Resolution,
        text: str,
        clear: bool = False,
        point: tuple[int, int] | None = None,
    ) -> dict[str, Any]:
        x, y = point or found.bounds.center
        win32.mouse_click(x, y)
        method = "value"
        used_value = rejected = False
        limit: int | None = None
        if action.params.get("input_method") != "keys":
            # (W9) Değer yolu Edit'in karakter sınırına uyar: sınırdan uzun WM_SETTEXT, kullanıcının
            # giremeyeceği bir girdidir (klavye yolu sınıra zaten uyar); bulduğu çökme kullanıcıya ulaşmaz.
            # Sınır, değerin yazılacağı UIA öğesinin kendi penceresinden okunur (noktadaki pencere yetmedi).
            node = self._element_at(x, y)
            limit = win32.edit_text_limit(x, y, node.hwnd if node is not None else 0)
            if limit is not None and len(text) > limit:
                text = text[:limit]
            else:
                limit = None
            try:
                used_value = self.uia.set_value(x, y, text, frozenset(self.proc.pids())) is not None
            except UiaCallFailed:
                # (ADR 0068) Sağlayıcı değeri hatayla reddederse (Flutter) kullanıcı gibi klavyeyle yazılır.
                rejected = True
        if not used_value:
            method = "keys"
            win32.send_key_events(keys.combo_events("ctrl+a"))
            if rejected:
                self.clock.sleep(SELECT_SETTLE_S)
            events = keys.combo_events("delete") if clear or not text else keys.text_events(text)
            sent = 0
            for chunk in keys.chunk_events(events):
                if not self._ensure_target():
                    raise _Refused(TARGET_NOT_FOREGROUND, f"Metin kısmi gönderildi: {sent}")
                win32.send_key_events(chunk)
                sent += len(chunk)
        node = self._typed_element(x, y, text) if rejected else self._element_at(x, y)
        text_after = (node.value or "")[:4096] if node else None
        return {
            **self._resolved(found),
            "text_after": text_after,
            "achieved": {
                "method": method,
                "length": len(text),
                **({"truncated_to_limit": limit} if limit is not None else {}),
            },
        }

    def _typed_element(self, x: int, y: int, text: str) -> RawNode | None:
        """(ADR 0068) Flutter tuşları sırayla işler: hemen okunan yarımdır ("Aegi"), kısalmış sanılır."""
        started = changed = self.clock.now()
        node = self._element_at(x, y)
        while node is not None and node.value != text:
            now = self.clock.now()
            if now - changed >= READ_QUIET_S or now - started >= READ_TIMEOUT_S:
                break
            self.clock.sleep(READ_POLL_S)
            latest = self._element_at(x, y)
            if latest is None or latest.value != node.value:
                changed = self.clock.now()
            node = latest
        return node

    def _element_at(self, x: int, y: int) -> RawNode | None:
        try:
            return self.uia.element_at(x, y)
        except UiaCallFailed:
            return None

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
                self._guard_point(*button.bounds.center)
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

    def _open_deep_link(self, action: Action) -> dict[str, Any]:
        if self.relaunch_with is None:
            raise _Refused(UNSUPPORTED)
        base = action.payload or ""
        pad = max(0, int(action.params.get("pad", 0) or 0))
        value = base + ("A" * pad)
        scheme = base.split(":", 1)[0].strip().lower() if ":" in base else ""
        if not scheme:
            scheme = str(action.params.get("component") or "").strip().lower()
        args = self._expand_for_key(scheme, value)
        settle_ms = max(0, int(action.params.get("settle_ms", self.cfg.surface.settle_ms)))
        return {"achieved": self._run_relaunch(args, settle_ms)}

    def _start_component(self, action: Action) -> dict[str, Any]:
        if self.relaunch_with is None:
            raise _Refused(UNSUPPORTED)
        comp_kind = action.params.get("kind")
        settle_ms = max(0, int(action.params.get("settle_ms", self.cfg.surface.settle_ms)))
        if comp_kind == "file":
            raw_file = action.params.get("file")
            if not raw_file or not isinstance(raw_file, str | Path):
                raise _Refused(FILE_NOT_FOUND, "Dosya yolu belirtilmedi")
            file_path = Path(raw_file).resolve()  # uygulama kendi klasöründe çalışır: göreli yol bozulur
            if not file_path.is_file():
                raise _Refused(FILE_NOT_FOUND, f"Dosya bulunamadı: {file_path}")
            ext = file_path.suffix.lower()
            if not ext:
                ext = str(action.params.get("component") or "").strip().lower()
            args = self._expand_for_key(ext, str(file_path))
            return {"achieved": self._run_relaunch(args, settle_ms)}
        if comp_kind == "argv":
            raw_args = action.params.get("args")
            if raw_args is None:
                argv: list[str] = []
            elif isinstance(raw_args, list | tuple):
                argv = [str(item) for item in raw_args]
            else:
                raise _Refused(UNSUPPORTED, "argv listesi geçersiz")
            return {"achieved": self._run_relaunch(argv, settle_ms)}
        raise _Refused(UNSUPPORTED, f"Bileşen türü desteklenmiyor: {comp_kind!r}")

    def _expand_for_key(self, key: str, value: str) -> list[str]:
        if key and self.entry_points is not None:
            commands = self.entry_points().commands
            template = commands.get(key) or commands.get(key.lower())
            if template:
                parsed = surface.parse_command(template)
                if parsed is not None:
                    return list(surface.expand_command(parsed, value)[1:])
        return [value]

    def _run_relaunch(self, args: Sequence[str], settle_ms: int) -> dict[str, Any]:
        assert self.relaunch_with is not None
        try:
            return self.relaunch_with(args, settle_ms)
        except OSError as exc:
            raise _Refused(LAUNCH_FAILED, f"Uygulama başlatılamadı: {exc}") from exc

    def _system(self, action: Action, screen: ScreenState) -> dict[str, Any]:
        raw_cmd = action.params.get("command")
        command = str(raw_cmd) if raw_cmd else ""
        required_name = SYSTEM_COMMANDS.get(command)
        if required_name is None:
            raise _Refused(UNSUPPORTED, f"Bilinmeyen sistem komutu: {command or '?'}")
        if self.capabilities is not None and Capability(required_name) not in self.capabilities():
            raise _Refused(UNSUPPORTED, f"Gerekli yetenek yok: {required_name}")
        if command == "kill_background":
            if self.kill_background is None:
                raise _Refused(UNSUPPORTED, "Arka plan süreç sonlandırma desteklenmiyor")
            if self._is_target_in_foreground():
                raise _Refused(
                    TARGET_IN_FOREGROUND,
                    "Hedef pencere ön planda; yalnızca arka plandaki süreç öldürülür",
                )
            self.kill_background()
            return {"achieved": {"killed": True}}
        if self.stress_ops is None:
            raise _Refused(UNSUPPORTED, "Windows stres bileşeni kurulmamış")
        extra: dict[str, Any] = {}
        if command == "paste" and action.target is not None:
            if not self._ensure_target():
                raise _Refused(TARGET_NOT_FOREGROUND)
            found = self._resolve(action, screen)
            assert found is not None
            x, y = found.bounds.center
            self._guard_point(x, y)
            win32.mouse_click(x, y)
            extra = self._resolved(found)
        target = self._stress_target()
        try:
            achieved = self.stress_ops.run(command, action.params, action.payload, target)
        except StressRefused as exc:
            raise _Refused(exc.code, exc.detail) from exc
        return {**extra, "achieved": achieved}

    def _is_target_in_foreground(self) -> bool:
        pids = self.proc.pids()
        if not pids:
            return False
        fg = win32.foreground_window()
        if not fg:
            return False
        info = win32.window_info(fg)
        if info is None or not window_owned(info, pids):
            return False
        if not info.visible or info.minimized:
            return False
        return not win32.is_iconic(info.hwnd)

    def _stress_target(self) -> StressTarget:
        pids = self.proc.pids()
        exe_path = self.proc.plan.exe
        return StressTarget(
            hwnd=self._target_hwnd(pids),
            pid=self._main_pid(pids),
            exe=str(exe_path) if exe_path is not None else None,
            cwd=str(exe_path.parent) if exe_path is not None else None,
        )

    def _target_hwnd(self, pids: set[int]) -> int | None:
        if pids:
            try:
                fg = win32.foreground_window()
                fg_info = win32.window_info(fg) if fg else None
            except DriverError:
                fg_info = None
            if fg_info is not None and window_owned(fg_info, pids):
                return fg_info.hwnd
        try:
            windows = self.proc.windows()
        except DriverError:
            windows = []
        return windows[0].hwnd if windows else None

    def _main_pid(self, pids: set[int]) -> int | None:
        started: Any = getattr(getattr(self.proc, "_popen", None), "pid", None)
        if isinstance(started, int) and started in pids:
            return started
        return min(pids) if pids else None


class _Refused(Exception):
    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(detail or code)
        self.code = code
