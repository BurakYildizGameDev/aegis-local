"""`AndroidDriver` — `BaseDriver`'ın Android gerçekleştirmesi (TDD-2 §6.13).

İnce bir cephedir: işi adb/ui/input/system_dialogs/device_state/install modülleri yapar.
Yetenekler DÜRÜST bildirilir: henüz gerçekleştirilmemiş olanlar (çökme olayları ve bellek/CPU A5,
ağ A13, snapshot sıfırlama, depolama okuma) beyan edilmez; motor ilgili oracle'ları kapatır.
"""

from __future__ import annotations

import io
import random
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from aegis.core.clock import Clock
from aegis.core.config import RunConfig
from aegis.core.errors import DriverError, InstallFailed
from aegis.core.models import (
    Action,
    ActionResult,
    ActionType,
    AppInfo,
    Capability,
    DeviceEvent,
    DeviceEventType,
    DeviceInfo,
    NetworkSpec,
    Platform,
    PreflightCheck,
    PreflightReport,
    ResetLevel,
    ScreenState,
    TargetSpec,
    TelemetrySnapshot,
)
from aegis.drivers.android.adb import AdbClient
from aegis.drivers.android.device_info import read_device_info
from aegis.drivers.android.device_state import DeviceStateGuard, prepare_device
from aegis.drivers.android.diagnostics import collect, diagnose
from aegis.drivers.android.input import AppTarget, InputPerformer
from aegis.drivers.android.install import (
    ApkMeta,
    apk_paths,
    check_compat,
    install,
    read_apk_meta,
    uninstall,
    verify_installed,
)
from aegis.drivers.android.system_dialogs import DialogState, classify, decide
from aegis.drivers.android.ui import UiReader, connect_u2, l1_screen_hash, parse_screen, short_activity
from aegis.drivers.base import BaseDriver

MAX_DIALOG_ROUNDS = 3
DIALOG_SETTLE_S = 0.5
SUPPORTED_LOCALES = ("en", "tr")
BASE_CAPABILITIES = frozenset(
    {
        Capability.UI_TREE,
        Capability.SCREENSHOT,
        Capability.TAP,
        Capability.LONG_PRESS,
        Capability.INPUT_TEXT,
        Capability.CLEAR_TEXT,
        Capability.SWIPE,
        Capability.SCROLL,
        Capability.BACK,
        Capability.KEY_EVENT,
        Capability.ROTATE,
        Capability.BACKGROUND_FOREGROUND,
        Capability.RAPID_TAP,
        Capability.RESET_RESTART,
        Capability.RESET_CLEAR_DATA,
        Capability.RESET_REINSTALL,
        Capability.DEEP_LINK,
        Capability.COMPONENT_LAUNCH,
    }
)


class AndroidDriver(BaseDriver):
    platform = Platform.ANDROID

    def __init__(
        self,
        adb: AdbClient,
        config: RunConfig,
        clock: Clock,
        rng: random.Random,
        guard_path: Path,
        run_id: str,
        apk_meta: ApkMeta | None = None,
        unrestored_runs: Sequence[Path] = (),
        u2_connect: Callable[[str], Any] = connect_u2,
    ) -> None:
        self.adb = adb
        self.config = config
        self.cfg = config.platform.android
        self.clock = clock
        self.rng = rng
        self.guard_path = guard_path
        self.run_id = run_id
        self.apk_meta = apk_meta
        self.unrestored_runs = tuple(unrestored_runs)
        self._u2_connect = u2_connect
        self._u2: Any = None
        self._device: DeviceInfo | None = None
        self._app: AppInfo | None = None
        self._target: TargetSpec | None = None
        self.guard: DeviceStateGuard | None = None
        self.reader: UiReader | None = None
        self.performer: InputPerformer | None = None
        self._events: list[DeviceEvent] = []
        self._dialogs = DialogState()
        self._last_screen: ScreenState | None = None
        self._screen_size: tuple[int, int] = (0, 0)
        self._secure_windows: set[str] = set()
        self._watch: tuple[str, ...] = ()
        self._torn_down = False
        self._ime_tracked = False

    # ------------------------------------------------------------ yetenekler / ortam
    def capabilities(self) -> frozenset[Capability]:
        return BASE_CAPABILITIES

    def preflight(self) -> PreflightReport:
        checks = [
            c
            for c in diagnose(
                collect(serial=self.adb.serial, check_accel=False, unrestored_runs=self.unrestored_runs)
            )
            if c.name not in {"avds", "emulator"}  # emülatörü CLI başlatır; burada yalnızca cihaz önemli
        ]
        device_ok = any(c.name == "device" and c.ok for c in checks)
        if device_ok and self.adb.serial:
            info = self.device_info()
            if self.apk_meta is not None:
                checks += check_compat(self.apk_meta, info)
            locale = (
                self.adb.getprop("persist.sys.locale") or self.adb.getprop("ro.product.locale") or "?"
            ).lower()
            checks.append(
                PreflightCheck(
                    name="locale",
                    ok=locale.startswith(SUPPORTED_LOCALES),
                    severity="warning",
                    detail=f"cihaz dili {locale}",
                    fix_hint=None
                    if locale.startswith(SUPPORTED_LOCALES)
                    else "Emülatör dilini İngilizce yapın",
                )
            )
            checks.append(self._check_u2())
        return PreflightReport(checks=tuple(checks))

    def _check_u2(self) -> PreflightCheck:
        try:
            self._connect()
        except Exception as exc:
            return PreflightCheck(
                name="uiautomator2",
                ok=False,
                severity="blocker",
                detail=f"uiautomator2 sunucusu başlatılamadı: {type(exc).__name__}: {exc}"[:300],
                fix_hint="adb bağlantısını ve /data/local/tmp yazılabilirliğini kontrol edin",
            )
        return PreflightCheck(
            name="uiautomator2", ok=True, severity="blocker", detail="uiautomator2 sunucusu hazır"
        )

    def _connect(self) -> Any:
        if self._u2 is None:
            if not self.adb.serial:
                raise DriverError("cihaz seçilmedi")
            device = self._u2_connect(self.adb.serial)
            _ = device.info  # sunucuyu başlatır ve doğrular
            self._u2 = device
        return self._u2

    def device_info(self) -> DeviceInfo:
        if self._device is None:
            self._device = read_device_info(self.adb)
            self._screen_size = (self._device.screen_width, self._device.screen_height)
        return self._device

    # ------------------------------------------------------------ kurulum
    def setup(self, target: TargetSpec, network: NetworkSpec | None) -> AppInfo:
        self._target = target
        meta = self.apk_meta or read_apk_meta(target.artifact_path)
        self.apk_meta = meta
        paths = [*apk_paths(target.artifact_path), *target.extra_artifacts]
        install(
            self.adb,
            paths,
            grant=self.cfg.grant_runtime_permissions,
            package=meta.package,
            allow_uninstall_existing=self.cfg.allow_uninstall_existing,
        )
        if not verify_installed(self.adb, meta.package, meta.version_code):
            raise InstallFailed(f"{meta.package} kuruldu ama doğrulanamadı (pm path / versionCode)")
        self.guard = DeviceStateGuard.create(
            self.adb,
            self.guard_path,
            self.run_id,
            self.adb.serial or "",
            datetime.now(UTC).isoformat(timespec="seconds"),
        )
        prepare_device(self.guard, self.cfg)
        device = self._connect()
        self.device_info()
        self.reader = UiReader(
            device, self.adb, self.cfg.ui.dump_timeout_s, self.cfg.ui.fallback_uiautomator_cli
        )
        self.performer = InputPerformer(
            device,
            self.adb,
            self.clock,
            self.cfg.input,
            AppTarget(meta.package, meta.launcher),
            self._screen_size,
            guard=self.guard,
            on_ime_needed=self._track_ime,
            on_reset=lambda action: self.reset_app_state(ResetLevel(action.params.get("level", "restart"))),
        )
        self.adb.shell("am", "force-stop", meta.package, check=False)
        self._app = AppInfo(
            app_id=meta.package,
            version_name=meta.version_name,
            version_code=meta.version_code,
            launcher_entry=meta.launcher,
            declared_screens=meta.activities,
            debuggable=meta.debuggable,
        )
        return self._app

    def _track_ime(self) -> None:
        """uiautomator2 IME'sine geçmeden önce özgün klavye ayarları guard'a yazılır."""
        if self.guard is None or self._ime_tracked:
            return
        self.guard.track_setting("secure", "default_input_method", "uiautomator2 IME")
        self.guard.track_setting("secure", "enabled_input_methods", "uiautomator2 IME")
        self._ime_tracked = True

    def _require(self) -> tuple[InputPerformer, UiReader, AppInfo]:
        if self.performer is None or self.reader is None or self._app is None:
            raise DriverError("setup() çağrılmadan kullanılamaz")
        return self.performer, self.reader, self._app

    def launch(self) -> None:
        performer, _, _ = self._require()
        performer.launch()

    def reset_app_state(self, level: ResetLevel) -> None:
        performer, _, app = self._require()
        package = app.app_id
        if level is ResetLevel.RESTART:
            self.adb.shell("am", "force-stop", package)
        elif level is ResetLevel.CLEAR_DATA:
            self.adb.shell("pm", "clear", package)
        elif level is ResetLevel.REINSTALL:
            assert self._target is not None
            uninstall(self.adb, package)
            install(
                self.adb,
                apk_paths(self._target.artifact_path),
                grant=self.cfg.grant_runtime_permissions,
                package=package,
            )
        else:
            raise DriverError(f"sıfırlama seviyesi desteklenmiyor: {level.value}")
        performer.launch()

    def teardown(self) -> None:
        """İdempotent: uygulamayı durdurur, uiautomator sunucusunu kapatır, guard'ı geri yükler."""
        if self._torn_down:
            return
        self._torn_down = True
        errors: list[str] = []
        if self._app is not None:
            self.adb.shell("am", "force-stop", self._app.app_id, check=False)
        if self.reader is not None:
            self.reader.close()
        if self._u2 is not None:
            try:
                self._u2.stop_uiautomator()
            except Exception as exc:
                errors.append(f"uiautomator durdurulamadı: {exc}")
        if self.guard is not None:
            errors += [
                f"#{e.entry.seq} {e.entry.key or e.entry.spec}: {e.error}" for e in self.guard.restore_all()
            ]
        if errors:
            raise DriverError("teardown eksik kaldı: " + "; ".join(errors))

    # ------------------------------------------------------------ gözlem
    def get_screen(self) -> ScreenState:
        _, reader, app = self._require()
        screen = self._read_screen(reader, app.app_id)
        for _ in range(MAX_DIALOG_ROUNDS):
            if not self._handle_dialog(screen):
                break
            self.clock.sleep(DIALOG_SETTLE_S)
            screen = self._read_screen(reader, app.app_id)
        self._last_screen = screen
        return screen

    def _read_screen(self, reader: UiReader, package: str) -> ScreenState:
        try:
            raw = reader.read_raw()
        except DriverError:
            current, activity = reader.current_app()
            return ScreenState(
                screen_hash=f"s:notree:{current}/{short_activity(current, activity)}",
                abstraction_level=1,
                foreground_app=current,
                window_name=short_activity(current, activity),
                is_target_app=current == package,
                elements=(),
                tree_available=False,
                captured_at=self.clock.now(),
            )
        parsed = parse_screen(raw.xml, package, self.cfg.ui.allowed_foreign_apps, self._screen_size)
        window = short_activity(raw.package, raw.activity)
        return ScreenState(
            screen_hash=l1_screen_hash(raw.package, window, parsed.elements),
            abstraction_level=1,
            foreground_app=raw.package,
            window_name=window,
            is_target_app=raw.package == package,
            elements=parsed.elements,
            tree_available=parsed.tree_available,
            secure_window=window in self._secure_windows,
            captured_at=self.clock.now(),
        )

    def _handle_dialog(self, screen: ScreenState) -> bool:
        dialog = classify(screen.elements, screen.foreground_app)
        if dialog is None:
            return False
        decision = decide(dialog, self.cfg.permission_dialog_policy, self.rng, self._dialogs)
        performer, _, _ = self._require()
        if decision.button is not None:
            x, y = decision.button.bounds.center
            self._connect().click(x, y)
        else:
            performer.perform(Action(action_id="", type=ActionType.BACK, origin="recovery"), screen)
        self._events.append(
            DeviceEvent(
                type=DeviceEventType.SYSTEM_DIALOG,
                timestamp=self.clock.now(),
                summary=f"{dialog.kind.value}: {decision.choice}",
                metadata={
                    "dialog": dialog.kind.value,
                    "choice": decision.choice,
                    "package": dialog.package,
                    "button": decision.button.locator.resource_id if decision.button else None,
                    "message": dialog.message,
                },
            )
        )
        return True

    def capture_screenshot(self, dest: Path) -> Path:
        dest.parent.mkdir(parents=True, exist_ok=True)
        try:
            self._connect().screenshot(str(dest))
        except Exception:
            dest.write_bytes(self.adb.exec_out("screencap", "-p", timeout_s=30))
        screen = self._last_screen
        if screen is not None and screen.elements and _is_black(dest):
            self._secure_windows.add(screen.window_name)  # FLAG_SECURE: hata değil, kanıt ağaçtan
        return dest

    def collect_telemetry(self) -> TelemetrySnapshot:
        """A4: yalnızca canlılık + PID + ön plan (bellek/CPU A5'te)."""
        _, reader, app = self._require()
        out = self.adb.shell("pidof", app.app_id, check=False, timeout_s=10).stdout.split()
        pid = int(out[0]) if out and out[0].isdigit() else None
        foreground = reader.current_app()[0] == app.app_id
        return TelemetrySnapshot(
            timestamp=self.clock.now(), process_alive=pid is not None, pid=pid, in_foreground=foreground
        )

    def drain_events(self) -> list[DeviceEvent]:
        """A4: yalnızca sistem diyaloğu olayları (logcat okuyucuları A5'te)."""
        events, self._events = self._events, []
        return events

    def watch_strings(self, values: tuple[str, ...]) -> None:
        self._watch = values  # logcat eşlemesi A5/A7'de

    # ------------------------------------------------------------ eylem
    def perform(self, action: Action) -> ActionResult:
        performer, _, _ = self._require()
        screen = self._last_screen or self.get_screen()
        result = performer.perform(action, screen)
        if action.type is ActionType.ROTATE and result.ok:
            self._refresh_size()
        return result

    def _refresh_size(self) -> None:
        try:
            width, height = self._connect().window_size()
        except Exception:
            return
        self._screen_size = (int(width), int(height))
        if self.performer is not None:
            self.performer.screen_size = self._screen_size


def _is_black(path: Path) -> bool:
    try:
        from PIL import Image, ImageStat

        with Image.open(io.BytesIO(path.read_bytes())) as image:
            stat = ImageStat.Stat(image.convert("L").resize((64, 64)))
        return stat.var[0] < 1.0 and stat.mean[0] < 8
    except Exception:
        return False
