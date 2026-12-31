"""Bellek içi sahte sürücü — TDD-1 §12.5, yol haritası A-Faz 2.

`FakeAppModel`'i bir "uygulama" gibi çalıştırır: gezinti yığını, yön, girilen metinler, ziyaret
sayıları ve süreç durumu tutar; modeldeki hatalar tetiklenince `DeviceEvent` kuyruğa yazılır.

Tamamen deterministiktir: zaman yalnızca verilen `Clock` ile ilerler (her aksiyon
`action_cost_ms`), PID'ler sıralı artar, stack trace'ler modelden türetilir. `FakeClock` ile
60 saniyelik bir koşu gerçek zamanda milisaniyeler sürer.

`duplicate_request` hataları cihaz olayı değil ağ olayıdır; sürücü arayüzünde ağ kanalı olmadığı
için `network_log`'a yazılır (ağ katmanı A13'te bağlanır).
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

from aegis.core.canary import StorageHit, StorageScan, StoreKind
from aegis.core.clock import Clock
from aegis.core.errors import AppNotRunning
from aegis.core.models import (
    Action,
    ActionResult,
    ActionType,
    AppInfo,
    AppLogLine,
    Bounds,
    Capability,
    DeviceEvent,
    DeviceEventType,
    DeviceInfo,
    ElementType,
    Locator,
    NetworkSpec,
    Platform,
    PreflightCheck,
    PreflightReport,
    ResetLevel,
    ScreenState,
    TargetSpec,
    TelemetrySnapshot,
    UIElement,
)
from aegis.core.textsearch import AhoCorasick
from aegis.drivers.base import UNSUPPORTED, BaseDriver
from aegis.drivers.fake.app_model import FakeAppModel, FakeBug, FakeElement, InputTrigger

LAUNCHER_APP = "fake.launcher"
_ELEMENT_TYPES: dict[str, ElementType] = {
    "button": ElementType.BUTTON,
    "input": ElementType.INPUT,
    "text": ElementType.TEXT,
    "list": ElementType.LIST,
    "checkbox": ElementType.CHECKBOX,
    "switch": ElementType.SWITCH,
    "image": ElementType.IMAGE,
}
_DEVICE_EVENT_FOR: dict[str, DeviceEventType] = {
    "crash_managed": DeviceEventType.CRASH_MANAGED,
    "crash_native": DeviceEventType.CRASH_NATIVE,
    "anr": DeviceEventType.ANR,
    "process_died": DeviceEventType.PROCESS_DIED,
    "oom_kill": DeviceEventType.OOM_KILL,
}
_KILLS_PROCESS = {"crash_managed", "crash_native", "process_died", "oom_kill"}
# 1×1 şeffaf PNG: sahte ekran görüntüsü (içerik önemsiz, deterministik).
_PNG_1X1 = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
    "1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082"
)


@dataclass(frozen=True)
class NetworkRecord:
    """`duplicate_request` hatasının ürettiği sahte istek kaydı."""

    timestamp: float
    endpoint: str
    count: int
    action_id: str


class FakeDriver(BaseDriver):
    platform = Platform.FAKE

    def __init__(self, model: FakeAppModel, clock: Clock) -> None:
        self.model = model
        self.clock = clock
        self._installed = False
        self._running = False
        self._in_foreground = False
        self._pid: int | None = None
        self._next_pid = 1000
        self._nav: list[str] = []
        self._landscape = False
        self._inputs: dict[tuple[str, str], str] = {}
        self._visits: dict[str, int] = {}
        self._leak_kb = 0
        self._actions_done = 0
        self._events: list[DeviceEvent] = []
        self._log: list[AppLogLine] = []  # uygulama log satırları (kanıt log penceresi)
        self._watched: tuple[str, ...] = ()
        self._flags: set[str] = set()  # kalıcı ("disk") bayraklar
        self._storage: dict[str, dict[str, str]] = {}  # dosya → {anahtar: değer} ("disk")
        self._foreign: str | None = None  # öndeki dış uygulama
        self._crashed_services: set[str] = set()
        self._task: list[str] | None = None  # arka planda öldürülen sürecin görev yığını (geri yükleme için)
        self.network_log: list[NetworkRecord] = []
        self.torn_down = False

    # ------------------------------------------------------------ yaşam döngüsü
    def capabilities(self) -> frozenset[Capability]:
        missing = {Capability.NETWORK_PROXY, Capability.HANDLE_METRICS}
        if not self.model.debuggable:
            missing.add(Capability.APP_STORAGE_READ)
        return frozenset(Capability) - missing

    def preflight(self) -> PreflightReport:
        return PreflightReport(
            checks=(
                PreflightCheck(
                    name="fake_model",
                    ok=True,
                    severity="blocker",
                    detail=f"{len(self.model.screens)} ekran, {len(self.model.bugs)} enjekte hata",
                ),
            )
        )

    def device_info(self) -> DeviceInfo:
        width, height = self._screen_size()
        return DeviceInfo(
            platform=Platform.FAKE,
            device_id="fake-0",
            os_version="fake",
            model="FakeDevice",
            screen_width=width,
            screen_height=height,
            density_dpi=self.model.density_dpi,
            is_emulator=True,
        )

    def setup(self, target: TargetSpec, network: NetworkSpec | None) -> AppInfo:
        self._installed = True
        self.torn_down = False
        windows = sorted({self._window(name) for name in self.model.screens})
        return AppInfo(
            app_id=self.model.app_id,
            version_name=self.model.version_name,
            version_code="1",
            launcher_entry=self._window(self.model.start),
            declared_screens=tuple(windows),
            debuggable=self.model.debuggable,
        )

    def launch(self) -> None:
        if not self._installed:
            raise AppNotRunning("uygulama kurulu değil (önce setup)")
        self.clock.sleep(self.model.launch_cost_ms / 1000)
        if not self._running:
            self._running = True
            self._pid = self._next_pid
            self._next_pid += 1
            self._nav = []
            start = next((s for f, s in self.model.start_if.items() if f in self._flags), self.model.start)
            self._navigate(start, action_id=None)
            self._fire(self._matching(lambda b: b.when.launch), action_id=None, handler="onCreate")
        self._foreign = None
        self._in_foreground = self._running

    def reset_app_state(self, level: ResetLevel) -> None:
        self._kill()
        if level is not ResetLevel.RESTART:
            self._inputs.clear()
            self._visits.clear()
            self._flags.clear()
            self._storage.clear()
            self._leak_kb = 0
        self.launch()

    def teardown(self) -> None:
        self._kill()
        self.torn_down = True

    # ------------------------------------------------------------ gözlem
    def get_screen(self) -> ScreenState:
        now = self.clock.now()
        if self._foreign is not None:
            return ScreenState(
                screen_hash="s:" + hashlib.sha256(self._foreign.encode()).hexdigest()[:8],
                abstraction_level=1,
                foreground_app=self._foreign,
                window_name=".Browser",
                is_target_app=False,
                elements=(),
                captured_at=now,
            )
        if not (self._running and self._in_foreground):
            return ScreenState(
                screen_hash="s:launcher",
                abstraction_level=1,
                foreground_app=LAUNCHER_APP,
                window_name=".Launcher",
                is_target_app=False,
                elements=(),
                captured_at=now,
            )
        name = self._nav[-1]
        return ScreenState(
            screen_hash="s:" + hashlib.sha256(name.encode()).hexdigest()[:8],
            abstraction_level=1,
            foreground_app=self.model.app_id,
            window_name=self._window(name),
            is_target_app=True,
            elements=tuple(
                self._ui_element(name, i, e) for i, e in enumerate(self.model.screens[name].elements)
            ),
            captured_at=now,
        )

    def capture_screenshot(self, dest: Path) -> Path:
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(_PNG_1X1)
        return dest

    def collect_telemetry(self) -> TelemetrySnapshot:
        curve = self.model.telemetry
        memory = curve.base_kb + curve.per_action_kb * self._actions_done + self._leak_kb
        return TelemetrySnapshot(
            timestamp=self.clock.now(),
            process_alive=self._running,
            pid=self._pid,
            in_foreground=self._running and self._in_foreground,
            memory_kb=memory if self._running else None,
            metrics={"leak_kb": float(self._leak_kb)},
        )

    def drain_events(self) -> list[DeviceEvent]:
        events, self._events = self._events, []
        return events

    def drain_log_lines(self) -> list[AppLogLine]:
        lines, self._log = self._log, []
        return lines

    def _logline(self, text: str) -> None:
        if self._running:
            self._log.append(AppLogLine(timestamp=self.clock.now(), text=f"{text}"[:4000]))

    def watch_strings(self, values: tuple[str, ...]) -> None:
        self._watched = tuple(values)

    # ------------------------------------------------------------ eylem
    def perform(self, action: Action) -> ActionResult:
        started = self.clock.now()
        self.clock.sleep(self.model.action_cost_ms / 1000)
        self._actions_done += 1
        target = action.target.resource_id if action.target is not None else ""
        self._logline(f"D/FakeRuntime({self._pid}): {action.type.value} {target or ''}".rstrip())
        try:
            extra = self._apply(action)
        except _ActionFailed as failure:
            return ActionResult(
                action_id=action.action_id,
                ok=False,
                error_code=failure.code,
                error_detail=failure.detail,
                started_at=started,
                ended_at=self.clock.now(),
            )
        return ActionResult(
            action_id=action.action_id, ok=True, started_at=started, ended_at=self.clock.now(), **extra
        )

    def _apply(self, action: Action) -> dict[str, Any]:
        handler = _HANDLERS.get(action.type)
        if handler is None:
            raise _ActionFailed(UNSUPPORTED, f"{action.type.value} desteklenmiyor")
        return handler(self, action)

    # -- uygulama içi aksiyonlar
    def _tap(self, action: Action) -> dict[str, Any]:
        screen, index, element = self._resolve(action)
        if not element.clickable:
            return self._resolved(screen, index, element)
        accepted = self._input_ok(screen, element)
        if element.logs_inputs:
            self._log_inputs(screen, element)  # doğrulamadan ÖNCE (T07 benzeri)
        if element.stores_inputs is not None:
            self._store_inputs(screen, element)
        if accepted:
            self._apply_flags(element)  # "diske yazma" tıklama işleyicisinde, olası çökmeden önce
        self._fire(
            self._matching(
                lambda b: (
                    b.when.screen == screen
                    and b.when.tap == element.id
                    and (b.when.field is None or self._field_matches(screen, b.when.field))
                )
            ),
            action.action_id,
            f"onClick_{element.id}",
        )
        achieved: dict[str, Any] = {}
        if "rotate_after_ms" in action.params and self._running:
            # İşlem sırasında döndürme (T03 benzeri): tıklama işleyicisinin başlattığı iş sürerken.
            delay = int(action.params["rotate_after_ms"])
            self.clock.sleep(delay / 1000)
            self._landscape = not self._landscape
            achieved = {
                "rotate_after_ms": delay,
                "orientation": "landscape" if self._landscape else "portrait",
            }
            self._fire(
                self._matching(lambda b: b.when.screen == screen and b.when.rotate_after_tap == element.id),
                action.action_id,
                f"onClick_{element.id}$lambda",
            )
        if self._running and accepted:
            if element.opens_app is not None:
                self._foreign = element.opens_app
                self._in_foreground = False
            elif element.goto is not None:
                if element.finish and self._nav:
                    self._nav.pop()
                self._navigate(element.goto, action.action_id)
        result = self._resolved(screen, index, element)
        if achieved:
            result["achieved"] = achieved
        return result

    def _field_matches(self, screen: str, trig: InputTrigger) -> bool:
        return _text_matches(trig, self._inputs.get((screen, trig.element), ""))

    def _screen_inputs(self, screen: str) -> list[tuple[str, str]]:
        ids = [e.id for e in self.model.screens[screen].elements if e.editable]
        return [(i, self._inputs[(screen, i)]) for i in ids if (screen, i) in self._inputs]

    def _log_inputs(self, screen: str, element: FakeElement) -> None:
        tag = self._window(screen).lstrip(".") or screen
        line = f"{element.id} " + " ".join(value for _, value in self._screen_inputs(screen))
        self._logline(f"D/{tag}({self._pid}): {line}")
        for value in AhoCorasick(self._watched).found_values(line):
            self._events.append(
                DeviceEvent(
                    type=DeviceEventType.LOG_MATCH,
                    timestamp=self.clock.now(),
                    pid=self._pid,
                    summary=f"{tag}: izlenen değer logda göründü",
                    raw=f"D {tag}: {line}"[:4000],
                    metadata={"value": value, "tag": tag, "level": "D", "own": True},
                )
            )

    def _store_inputs(self, screen: str, element: FakeElement) -> None:
        spec = element.stores_inputs
        assert spec is not None
        content = self._storage.setdefault(spec.file, {})
        for key, value in self._screen_inputs(screen):
            content[key] = hashlib.sha256(value.encode()).hexdigest() if spec.encrypted else value

    def scan_storage(self, values: tuple[str, ...]) -> StorageScan:
        if not self.model.debuggable:
            return StorageScan(supported=False)
        automaton = AhoCorasick(values)
        hits: list[StorageHit] = []
        size = 0
        for path in sorted(self._storage):
            for key, stored in sorted(self._storage[path].items()):
                size += len(key) + len(stored)
                for value in automaton.found_values(stored):
                    hits.append(
                        StorageHit(
                            value=value,
                            path=path,
                            store=_store_kind(path),
                            location=key,
                            excerpt=f"{key}={stored.replace(value, '«…»')}"[:200],
                        )
                    )
        return StorageScan(
            supported=True, files_scanned=len(self._storage), bytes_scanned=size, hits=tuple(hits)
        )

    def _input_ok(self, screen: str, element: FakeElement) -> bool:
        need = element.requires_input
        return need is None or self._inputs.get((screen, need.element)) == need.equals

    def _apply_flags(self, element: FakeElement) -> None:
        if element.sets_flag:
            self._flags.add(element.sets_flag)
        if element.clears_flag:
            self._flags.discard(element.clears_flag)
        if element.toggles_flag:
            self._flags ^= {element.toggles_flag}

    def _input(self, action: Action) -> dict[str, Any]:
        screen, index, element = self._resolve(action)
        if not element.editable:
            raise _ActionFailed("NOT_EDITABLE", f"{element.id} düzenlenebilir değil")
        text = action.payload or ""
        if element.max_length is not None:
            text = text[: element.max_length]
        self._inputs[(screen, element.id)] = text

        def matches(bug: FakeBug) -> bool:
            trig = bug.when.input
            if bug.when.screen != screen or trig is None or trig.element != element.id:
                return False
            return _text_matches(trig, text)

        self._fire(self._matching(matches), action.action_id, f"onInput_{element.id}")
        result = self._resolved(screen, index, element)
        result["text_after"] = text
        return result

    def _clear(self, action: Action) -> dict[str, Any]:
        screen, index, element = self._resolve(action)
        self._inputs.pop((screen, element.id), None)
        result = self._resolved(screen, index, element)
        result["text_after"] = ""
        return result

    def _rapid_tap(self, action: Action) -> dict[str, Any]:
        screen, index, element = self._resolve(action)
        count = int(action.params.get("count", 20))
        interval_ms = int(action.params.get("interval_ms", 50))
        self.clock.sleep(max(0, count - 1) * interval_ms / 1000)

        def matches(bug: FakeBug) -> bool:
            trig = bug.when.rapid_tap
            return (
                bug.when.screen == screen
                and trig is not None
                and trig.element == element.id
                and count > trig.count_gt
            )

        for bug in self._matching(matches):
            if bug.then == "duplicate_request" and bug.endpoint:
                self.network_log.append(
                    NetworkRecord(self.clock.now(), bug.endpoint, count, action.action_id)
                )
        self._fire(
            [b for b in self._matching(matches) if b.then != "duplicate_request"],
            action.action_id,
            f"onClick_{element.id}",
        )
        if self._running and element.clickable and element.goto is not None:
            self._navigate(element.goto, action.action_id)
        result = self._resolved(screen, index, element)
        result["achieved"] = {"count": count, "intervals_ms": [interval_ms] * max(0, count - 1)}
        return result

    def _rotate(self, action: Action) -> dict[str, Any]:
        self._require_app()
        wanted = str(action.params.get("orientation") or "")[:1]
        self._landscape = {"n": False, "p": False, "u": False, "l": True, "r": True}.get(
            wanted, not self._landscape
        )
        screen = self._nav[-1]
        self._fire(
            self._matching(lambda b: b.when.screen == screen and b.when.rotate),
            action.action_id,
            "onConfigurationChanged",
        )
        return {"achieved": {"orientation": "landscape" if self._landscape else "portrait"}}

    def _background(self, action: Action) -> dict[str, Any]:
        self._require_app()
        screen = self._nav[-1]
        self._in_foreground = False
        self._fire(
            self._matching(lambda b: b.when.screen == screen and b.when.background),
            action.action_id,
            "onStop",
        )
        duration_ms = int(action.params.get("duration_ms", 0))
        if duration_ms:
            self.clock.sleep(duration_ms / 1000)
        return {"achieved": {"duration_ms": duration_ms}}

    def _foreground(self, action: Action) -> dict[str, Any]:
        method = "recents" if action.params.get("via") == "recents" else "launcher"
        if not self._running and self._task:
            return self._restore_task(action, method)
        if not self._running:
            raise _ActionFailed("APP_NOT_RUNNING", "uygulama çalışmıyor")
        self._foreign = None
        self._in_foreground = True
        return {"achieved": {"method": method}}

    def _restore_task(self, action: Action, method: str) -> dict[str, Any]:
        """Süreç ölümü sonrası: yeni süreç, görev yığını kayıtlı durumdan (aynı ekran) geri yüklenir."""
        assert self._task is not None
        self._running = True
        self._in_foreground = True
        self._foreign = None
        self._pid = self._next_pid
        self._next_pid += 1
        self._nav, self._task = self._task, None
        top = self._nav[-1]
        self._fire(
            self._matching(lambda b: b.when.screen == top and b.when.restore),
            action.action_id,
            "onCreate",
        )
        return {"achieved": {"method": method, "restored": True}}

    def _system(self, action: Action) -> dict[str, Any]:
        command = action.params.get("command")
        if command == "trim_memory":
            if not self._running:
                raise _ActionFailed("APP_NOT_RUNNING", "uygulama çalışmıyor")
            return {"achieved": {"level": str(action.params.get("level") or "RUNNING_CRITICAL")}}
        if command == "kill_background":
            if self._running and self._in_foreground and self._foreign is None:
                raise _ActionFailed(
                    "TARGET_IN_FOREGROUND", "hedef önde: yalnızca arka plandaki süreç öldürülür"
                )
            if not self._running:
                return {"achieved": {"killed": False}}
            pid = self._pid
            self._task = list(self._nav)
            self._running = False
            self._in_foreground = False
            self._pid = None
            return {"achieved": {"killed": True, "pid": pid}}
        if command == "change_setting":  # ekran yeniden kurulur, kayıtlı durum geri gelir
            return {"achieved": {k: action.params.get(k) for k in ("setting", "restore")}}
        raise _ActionFailed(UNSUPPORTED, f"bilinmeyen sistem komutu: {command}")

    def _back(self, action: Action) -> dict[str, Any]:
        count = int(action.params.get("count", 1))
        if count > 1:
            interval_ms = int(action.params.get("interval_ms", 100))
            for i in range(count):
                if i:
                    self.clock.sleep(interval_ms / 1000)
                self._back_once()
            return {"achieved": {"count": count, "intervals_ms": [interval_ms] * (count - 1)}}
        return self._back_once()

    def _back_once(self) -> dict[str, Any]:
        if self._foreign is not None:
            self._foreign = None  # dış uygulamadan geri: hedef uygulama tekrar önde
            self._in_foreground = self._running
            return {}
        if self._running and self._in_foreground:
            if self.model.screens[self._nav[-1]].back_blocked:
                return {}
            if len(self._nav) > 1:
                self._nav.pop()
            else:
                self._in_foreground = False  # kök ekranda BACK → başlatıcıya
        return {}

    def _noop(self, action: Action) -> dict[str, Any]:
        return {}

    def _wait(self, action: Action) -> dict[str, Any]:
        self.clock.sleep(int(action.params.get("ms", 0)) / 1000)
        return {}

    def _launch_action(self, action: Action) -> dict[str, Any]:
        self.launch()
        return {}

    def _reset_action(self, action: Action) -> dict[str, Any]:
        self.reset_app_state(ResetLevel(action.params.get("level", ResetLevel.RESTART.value)))
        return {}

    def _deep_link(self, action: Action) -> dict[str, Any]:
        uri = action.payload or ""
        target = next(
            (s for prefix, s in sorted(self.model.deep_links.items()) if uri.startswith(prefix)), None
        )
        extra = self._open_external(target, f"deep link işleyicisi yok: {uri!r}", action)
        screen = self._nav[-1] if self._nav else ""
        self._fire(
            self._matching(
                lambda b: (
                    b.when.screen == screen
                    and b.when.link_contains is not None
                    and b.when.link_contains in uri
                )
            ),
            action.action_id,
            "onCreate",
        )
        wanted = parse_qs(urlsplit(uri).query).get(self.model.open_redirect or "", [])
        if wanted and self._running:
            self._foreign = "fake.browser"
            self._in_foreground = False
            host = urlsplit(wanted[0]).hostname or ""
            self._events.append(
                DeviceEvent(
                    type=DeviceEventType.LEFT_TARGET_APP,
                    timestamp=self.clock.now(),
                    summary=f"uygulama dış adres açtı: https://{host}",
                    metadata={"source": "activity_start", "host": host, "foreground_app": "fake.browser"},
                )
            )
        return extra

    def _component(self, action: Action) -> dict[str, Any]:
        name = str(action.params.get("component") or action.payload or "")
        kind = action.params.get("kind", "activity")
        if kind == "provider":
            return {"achieved": self._provider(action.params)}
        if kind != "activity":
            return self._start_background(name, action)
        extra = self._open_external(self.model.components.get(name), "bileşen yok", action)
        keys = {str(e["key"]) for e in action.params.get("extras") or ()}
        screen = self._nav[-1] if self._nav else ""
        self._fire(
            self._matching(
                lambda b: (
                    b.when.screen == screen
                    and b.when.component_missing_extra is not None
                    and b.when.component_missing_extra not in keys
                )
            ),
            action.action_id,
            "onCreate",
        )
        return extra

    def _start_background(self, name: str, action: Action) -> dict[str, Any]:
        spec = self.model.background.get(name)
        if spec is None:
            raise _ActionFailed("COMPONENT_NOT_FOUND", "bileşen yok")
        keys = {str(e["key"]) for e in action.params.get("extras") or ()}
        stop = bool(action.params.get("stop"))
        if stop and spec.restarts and name in self._crashed_services:
            self._crashed_services.discard(name)
        elif stop or spec.missing_extra is None or spec.missing_extra in keys:
            return {}
        else:
            self._crashed_services.add(name)
        text = f"{spec.exception}: {spec.message}".rstrip(": ")
        raw = f"{text}\n\tat {name}.onReceive(Fake.kt:1)\n"
        metadata: dict[str, Any] = {"action_id": action.action_id}
        if any(
            marker in raw
            for marker in (
                "android.app.BackgroundServiceStartNotAllowedException",
                "android.app.ForegroundServiceStartNotAllowedException",
                "java.lang.IllegalStateException: Not allowed to start service Intent",
            )
        ):
            metadata["background_start_refused"] = True
        self._events.append(
            DeviceEvent(
                type=DeviceEventType.CRASH_MANAGED,
                timestamp=self.clock.now(),
                pid=self._pid,
                summary=text,
                raw=raw,
                metadata=metadata,
            )
        )
        self._kill()
        return {}

    def _provider(self, params: dict[str, Any]) -> dict[str, Any]:
        authority, _, path = str(params["uri"]).removeprefix("content://").partition("/")
        spec = self.model.providers.get(authority)
        if spec is None or spec.component != params.get("component"):
            raise _ActionFailed("COMPONENT_NOT_FOUND", "provider yok")
        if params.get("op") == "read":
            if spec.files == "none":
                raise _ActionFailed("PROVIDER_NO_FILES", "dosya desteklenmiyor")
            found = spec.files == "traversal" and "..%2F" in path
            return {"chars": 20 if found else 0, "marker_found": found}
        if spec.paths is not None and path not in spec.paths:
            raise _ActionFailed("PROVIDER_ERROR", "java.lang.IllegalArgumentException: Unknown URI")
        if spec.sql and "sqlite_master" in str(params.get("projection")):
            return {"rows": 2, "columns": ["type", "name", "tbl_name", "rootpage", "sql"]}
        return {"rows": spec.rows, "columns": list(spec.columns) if spec.rows else []}

    def _open_external(self, target: str | None, error: str, action: Action) -> dict[str, Any]:
        if target is None:
            raise _ActionFailed("NO_HANDLER", error)
        if not self._running:
            self.launch()
        self._in_foreground = True
        self._navigate(target, action.action_id)
        return {}

    # ------------------------------------------------------------ yardımcılar
    def _require_app(self) -> None:
        if not (self._running and self._in_foreground):
            raise _ActionFailed("APP_NOT_RUNNING", "hedef uygulama ön planda değil")

    def _resolve(self, action: Action) -> tuple[str, int, FakeElement]:
        self._require_app()
        if action.target is None:
            raise _ActionFailed("NO_TARGET", f"{action.type.value} hedef öğe ister")
        screen = self._nav[-1]
        elements = self.model.screens[screen].elements
        loc = action.target
        for index, element in enumerate(elements):
            if loc.resource_id is not None and loc.resource_id == element.id:
                return screen, index, element
        for index, element in enumerate(elements):
            if loc.text and loc.text == element.text:
                return screen, index, element
        for index, element in enumerate(elements):
            if loc.structural_path == f"0/{index}":
                return screen, index, element
        raise _ActionFailed("ELEMENT_NOT_FOUND", f"{screen} ekranında öğe bulunamadı")

    def _resolved(self, screen: str, index: int, element: FakeElement) -> dict[str, Any]:
        return {"resolved_bounds": self._bounds(index), "resolved_by": "resource_id"}

    def _navigate(self, screen: str, action_id: str | None) -> None:
        self._nav.append(screen)
        self._visits[screen] = self._visits.get(screen, 0) + 1
        self._leak_kb += self.model.screens[screen].leak_kb
        visits = self._visits[screen]
        self._fire(
            self._matching(
                lambda b: (
                    b.when.screen == screen
                    and b.when.visit_count_gt is not None
                    and visits > b.when.visit_count_gt
                )
            ),
            action_id,
            "onResume",
        )

    def _matching(self, predicate: Any) -> list[FakeBug]:
        return [
            bug
            for bug in self.model.bugs
            if predicate(bug) and (bug.when.flag is None or bug.when.flag in self._flags)
        ]

    def _fire(self, bugs: list[FakeBug], action_id: str | None, handler: str) -> None:
        for bug in bugs:
            if not self._running:
                return  # önceki hata süreci öldürdü
            if bug.then == "duplicate_request":
                continue
            screen = self._nav[-1] if self._nav else self.model.start
            for raw_line in self._raw(bug, screen, handler).splitlines():
                self._logline(f"E/AndroidRuntime({self._pid}): {raw_line}")
            self._events.append(
                DeviceEvent(
                    type=_DEVICE_EVENT_FOR[bug.then],
                    timestamp=self.clock.now(),
                    pid=self._pid,
                    summary=f"{bug.exception}: {bug.message}".rstrip(": ")
                    if bug.then != "anr"
                    else f"ANR in {self.model.app_id} ({self._window(screen)})",
                    raw=self._raw(bug, screen, handler),
                    metadata={"bug_id": bug.id, "action_id": action_id, "screen": screen},
                )
            )
            if bug.then in _KILLS_PROCESS:
                self._kill()

    def _raw(self, bug: FakeBug, screen: str, handler: str) -> str:
        cls = f"{self.model.app_id}.{screen.capitalize()}Screen"
        lib = f"/data/app/{self.model.app_id}/lib/libfake.so"
        if bug.then == "crash_native":
            return (
                "signal 6 (SIGABRT), code -1 (SI_QUEUE)\nbacktrace:\n"
                f"      #00 pc 0000000000001234  {lib} ({handler}+12)\n"
                f"      #01 pc 0000000000005678  {lib} (dispatch+40)\n"
            )
        if bug.then == "anr":
            return (
                '"main" prio=5 tid=1 Sleeping\n  at java.lang.Thread.sleep(Native method)\n'
                f"  at {cls}.{handler}(Fake.kt:1)\n"
            )
        message = f": {bug.message}" if bug.message else ""
        return (
            f"FATAL EXCEPTION: main\nProcess: {self.model.app_id}, PID: {self._pid}\n"
            f"{bug.exception}{message}\n"
            f"\tat {cls}.{handler}(Fake.kt:1)\n"
            f"\tat {self.model.app_id}.FakeRuntime.dispatch(FakeRuntime.kt:1)\n"
        )

    def _kill(self) -> None:
        self._task = None
        self._running = False
        self._in_foreground = False
        self._foreign = None
        self._pid = None
        self._nav = []

    def _window(self, screen: str) -> str:
        return self.model.screens[screen].window or screen

    def _screen_size(self) -> tuple[int, int]:
        w, h = self.model.screen_width, self.model.screen_height
        return (h, w) if self._landscape else (w, h)

    def _bounds(self, index: int) -> Bounds:
        width, _ = self._screen_size()
        top = 200 + index * 160
        return Bounds(x1=40, y1=top, x2=width - 40, y2=top + 120)

    def _ui_element(self, screen: str, index: int, element: FakeElement) -> UIElement:
        bounds = self._bounds(index)
        text = self._inputs.get((screen, element.id), element.text)
        class_name = f"fake.{element.type.capitalize()}"
        return UIElement(
            element_id=f"{screen}/{element.id}",
            element_type=_ELEMENT_TYPES[element.type],
            text=text,
            hint=element.hint,
            bounds=bounds,
            clickable=element.clickable,
            editable=element.editable,
            checkable=element.type in {"checkbox", "switch"},
            password=element.password,
            locator=Locator(
                resource_id=element.id,
                text=element.text or None,
                class_name=class_name,
                structural_path=f"0/{index}",
                bounds=bounds,
            ),
        )


def _text_matches(trig: InputTrigger, text: str) -> bool:
    if trig.length_gt is not None:
        return len(text) > trig.length_gt
    return trig.contains is not None and trig.contains in text


def _store_kind(path: str) -> StoreKind:
    head = path.split("/", 1)[0]
    return {"shared_prefs": "prefs", "databases": "db", "files": "files"}.get(head, "other")  # type: ignore[return-value]


class _ActionFailed(Exception):
    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail


_HANDLERS: dict[ActionType, Callable[[FakeDriver, Action], dict[str, Any]]] = {
    ActionType.TAP: FakeDriver._tap,
    ActionType.LONG_PRESS: FakeDriver._tap,
    ActionType.INPUT_TEXT: FakeDriver._input,
    ActionType.CLEAR_TEXT: FakeDriver._clear,
    ActionType.RAPID_TAP: FakeDriver._rapid_tap,
    ActionType.ROTATE: FakeDriver._rotate,
    ActionType.BACKGROUND: FakeDriver._background,
    ActionType.FOREGROUND: FakeDriver._foreground,
    ActionType.BACK: FakeDriver._back,
    ActionType.SWIPE: FakeDriver._noop,
    ActionType.SCROLL: FakeDriver._noop,
    ActionType.KEY: FakeDriver._noop,
    ActionType.WAIT: FakeDriver._wait,
    ActionType.LAUNCH: FakeDriver._launch_action,
    ActionType.RESET: FakeDriver._reset_action,
    ActionType.OPEN_DEEP_LINK: FakeDriver._deep_link,
    ActionType.START_COMPONENT: FakeDriver._component,
    ActionType.SYSTEM: FakeDriver._system,
}
