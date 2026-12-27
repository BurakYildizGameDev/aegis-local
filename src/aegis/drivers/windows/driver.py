"""Windows masaüstü sürücüsünün BaseDriver cephesi (ADR 0042)."""

from __future__ import annotations

import hashlib
import os
import shutil
import time
from collections import deque
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import psutil

from aegis.core.canary import StorageHit, StorageScan
from aegis.core.clock import Clock
from aegis.core.config import RunConfig
from aegis.core.errors import DriverError, DriverTimeout, InstallFailed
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
    EntryPoints,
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
from aegis.drivers.base import BaseDriver
from aegis.drivers.windows import (
    app_proxy,
    dialogs,
    environment,
    installer,
    jab,
    ntstatus,
    screenshot,
    surface,
    tree,
    win32,
)
from aegis.drivers.windows.app_proxy import WEBVIEW2_ARGS_ENV
from aegis.drivers.windows.dbwin import DebugOutputCapture
from aegis.drivers.windows.eventlog import EventLogReader, WinEvent, extract_dotnet_exception
from aegis.drivers.windows.input import WinInputPerformer
from aegis.drivers.windows.process import (
    AppProcess,
    LaunchPlan,
    expand_data_paths,
    resolve_launch,
    target_on_screen,
    window_owned,
)
from aegis.drivers.windows.storage import (
    ReadOnlyRegistryBackend,
    WinRegReadOnlyBackend,
    build_scan_roots,
    expand_registry_keys,
    scan_files,
    scan_registry,
)
from aegis.drivers.windows.stress_ops import StressApi, WinStressOps
from aegis.drivers.windows.stress_win32 import WinStressApi
from aegis.drivers.windows.types import RawTree, WindowInfo
from aegis.drivers.windows.uia import UiaClient, WindowGone
from aegis.drivers.windows.wer import GuardThemeSetter, WindowsRegistryGuard

_CAPABILITIES = frozenset(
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
        Capability.BACKGROUND_FOREGROUND,
        Capability.RAPID_TAP,
        Capability.RESET_RESTART,
        Capability.MEMORY_METRICS,
        Capability.CPU_METRICS,
        Capability.HANDLE_METRICS,
        Capability.CRASH_EVENTS,
        Capability.EXIT_REASON,
        Capability.DEEP_LINK,
        Capability.COMPONENT_LAUNCH,
        Capability.APP_STORAGE_READ,
        Capability.MEMORY_PRESSURE,
        Capability.PROCESS_KILL,
        Capability.WINDOW_RESIZE,
        Capability.DPI_CHANGE,
        Capability.SECOND_INSTANCE,
        Capability.CLIPBOARD,
    }
)
LOG_LINE_MAX = 64 * 1024  # LOG_MATCH ham metni ve kanıt log satırı üst sınırı (Android RAW_LIMIT ile aynı)
LOG_LINES_KEPT = 500  # drain_log_lines arasında tutulan en çok satır
EVENTLOG_TEXT_POLL_S = 2.0  # Event Log canary taraması en sık bu aralıkla (her biri bir wevtutil süreci)


# (W9b) Soğuk JVM koşucuda 13–17 sn'de pencere açar; süreç ölürse bekleme zaten hemen biter.
LAUNCH_WINDOW_TIMEOUT_S = 30.0
WINDOW_GONE_RETRIES = 3  # okuma sırasında kapanan pencere için yeniden deneme
WINDOW_GONE_SETTLE_S = 0.2
HIDDEN_WINDOW_RETRIES = 3  # ön plandaki gizli hedef pencerenin görünmesi için bekleme sayısı
HIDDEN_WINDOW_SETTLE_S = 0.2
HANG_PROBE_TIMEOUT_MS = 250
HANG_THRESHOLD_S = 5.0
HANG_PROBE_MIN_INTERVAL_S = 1.0
# (W9b) Takılma bu kadar sürerse düzelmesi beklenmeden "düzelmedi" olarak bildirilir.
HANG_CONFIRM_S = 20.0
RECENT_ACTIONS = 8
# (W9) Uygulamanın kendi seçtiği çıkış kodu üst sınırı (ExitProcess(n)); NTSTATUS çökmeleri 0xC…, .NET
# barındırıcı hataları 0x8000… aralığındadır.
APP_CHOSEN_EXIT_MAX = 0xFFFF
CHROMIUM_A11Y_FLAG = "--force-renderer-accessibility"
JAB_CONNECT_TIMEOUT_S = 5.0  # (W9b) yeniden başlatılan JVM'in Java Access Bridge'e bağlanması
CHROMIUM_AUTO_MIN_ACTIONABLE = 3
FLUTTER_TREE_TIMEOUT_S = 2.0  # (ADR 0068) Flutter ağacı ilk UIA okumasından sonra kurar; pencere başına
FLUTTER_TREE_POLL_S = 0.25
# (ADR 0069) Flutter'ın erişilebilirlik kodundaki bilinen hataların çıkış kodları ve modülü.
FLUTTER_CRASH_CODES = frozenset({0xC0000005, 0xC000041D})
FLUTTER_MODULE = "flutter_windows.dll"


def _has_chromium_webview(raw: RawTree, elements: Sequence[UIElement]) -> bool:
    if any(el.element_type is ElementType.WEBVIEW for el in elements):
        return True
    stack = [raw.root]
    while stack:
        node = stack.pop()
        if not node.offscreen and tree.element_type(node) is ElementType.WEBVIEW:
            return True
        stack.extend(node.children)
    return False


def _actionable_count(elements: Sequence[UIElement]) -> int:
    return sum(1 for el in elements if el.clickable or el.editable or el.checkable)


@dataclass(frozen=True)
class _PendingHang:
    """(W9b) Eşiği geçmiş, sonucu (düzeldi / düzelmedi) beklenen takılma."""

    start: float
    qualified_at: float
    pid: int
    hwnd: int
    window_name: str
    is_hung: bool
    send_message_timeout: bool
    action: tuple[float, str, str, str] | None


def _viewport(info: WindowInfo) -> Bounds:
    """(W9, ADR 0047 §3) Kör mod ızgarasının alanı: hedef pencerenin istemci alanı; okunamazsa
    pencerenin kendisi."""
    try:
        rect = win32.client_rect_screen(info.hwnd)
    except DriverError:
        rect = None
    x1, y1, x2, y2 = rect or info.rect
    return Bounds(x1=x1, y1=y1, x2=x2, y2=y2)


class WindowsDriver(BaseDriver):
    platform = Platform.WINDOWS

    def __init__(
        self,
        config: RunConfig,
        clock: Clock,
        run_dir: Path,
        *,
        allow_unisolated: bool,
        allow_clear_data: bool = False,
        allow_install: bool = False,
        uia_factory: Callable[[int], UiaClient] = UiaClient,
        eventlog_factory: Callable[[], EventLogReader] | None = None,
        dbwin_factory: Callable[[], DebugOutputCapture] | None = None,
        eventlog_wait_s: float = 10.0,
        wer_guard_factory: Callable[[Path], WindowsRegistryGuard] | None = None,
        target_exe: Path | None = None,
        launch_plan: LaunchPlan | None = None,
        unrestored_runs: Sequence[Path] = (),
        registry_backend: ReadOnlyRegistryBackend | None = None,
        classes_reader: surface.ClassesReader | None = None,
        stress_api: StressApi | None = None,
        wall: Callable[[], float] = time.time,
    ) -> None:
        self.config, self.clock, self.run_dir = config, clock, run_dir
        self.cfg = config.platform.windows
        self.allow_unisolated = allow_unisolated
        self.allow_clear_data = allow_clear_data
        self.allow_install = allow_install
        self._package: installer.InstalledPackage | None = None  # (W11) koşu için kurulan paket
        self.unrestored_runs = tuple(unrestored_runs)
        self.uia_factory = uia_factory
        self._eventlog_factory = eventlog_factory
        self._dbwin_factory = dbwin_factory
        self._eventlog_wait_s = max(0.0, eventlog_wait_s)
        self._wer_guard_factory = wer_guard_factory
        self._registry_backend = registry_backend
        self._classes_reader = classes_reader
        self._stress_api = stress_api
        self._wall = wall
        self._setup_time: float | None = None
        self._initial_plan = launch_plan
        self.target_exe = (
            target_exe if target_exe is not None else (launch_plan.exe if launch_plan is not None else None)
        )
        self.target: TargetSpec | None = None
        self.plan: LaunchPlan | None = None
        self.proc: AppProcess | None = None
        self.uia: UiaClient | None = None
        self.performer: WinInputPerformer | None = None
        self.stress_ops: WinStressOps | None = None
        self._eventlog: EventLogReader | None = None
        self._dbwin: DebugOutputCapture | None = None
        self._watch_values: tuple[str, ...] = ()
        self._log_lines: list[AppLogLine] = []
        self._next_eventlog_text_poll = 0.0
        self._wer_guard: WindowsRegistryGuard | None = None
        self._entry_points: EntryPoints | None = None
        self._app_info: AppInfo | None = None
        self._last_screen: ScreenState | None = None
        self._events: list[DeviceEvent] = []
        self._notices: list[dict[str, Any]] = []
        self._dialogs_seen: set[int] = set()
        self._partial_key: tuple[str | None, bool] | None = None
        self._secure_windows: set[str] = set()
        self._known_pids: set[int] = set()
        self._past_pids: set[int] = set()  # koşu boyunca hedefin olmuş bütün süreçler
        self._cpu_previous: tuple[float, float] | None = None
        self._ui_cpu_previous: tuple[int, float, float] | None = None  # (W9b) (tid, zaman, cpu sn)
        self._closing = False
        self._closed_by_back = 0.0
        self._closed_by_user = 0.0
        self._death_reported = False
        self._excluded_reported: set[int] = set()
        self._hang_since: float | None = None
        self._hang_reported = False
        self._hang_pending: _PendingHang | None = None
        # (W9b) Son aksiyonlar (zaman, tür, stres, komut): ANR'yi tetikleyen, takılmadan önceki aksiyondur.
        self._recent_actions: deque[tuple[float, str, str, str]] = deque(maxlen=RECENT_ACTIONS)
        self._last_hang_probe: float | None = None
        self._last_target_hwnd: int | None = None
        self._last_target_window_name = ""
        self._torn_down = False
        self._can_manage_process = False
        self._extra_launch_args: tuple[str, ...] = ()
        self._extra_env: dict[str, str] = {}
        self._chromium_a11y_decided = self.cfg.chromium_accessibility == "never"
        self._flutter_seen = False  # hedefte Flutter penceresi UIA ile okundu
        self._flutter_since: dict[int, float] = {}  # pencere → ağacı ilk kez boş görülen an
        self._java_env: dict[str, str] = {}
        self._network: NetworkSpec | None = None  # (W13) proxy çalıştığı sürece dolu
        self._java_a11y_decided = self.cfg.java_access_bridge == "never"
        self._jab_client: jab.JabClient | None = None
        self._jab_tree_reported = False

    def capabilities(self) -> frozenset[Capability]:
        caps = set(_CAPABILITIES)
        plan = self.plan or self._initial_plan
        if plan is not None and plan.kind == "portable":
            caps.update(
                {
                    Capability.RESET_REINSTALL,
                    Capability.RESET_CLEAR_DATA,
                }
            )
        elif plan is not None and plan.kind == "installed" and self.allow_clear_data:
            caps.add(Capability.RESET_CLEAR_DATA)
        # Yetenekler kurulumdan önce okunur: MSIX kurucusu da AUMID ile başlatılacak.
        msix = plan is not None and plan.kind == "installer" and plan.source.suffix.lower() != ".msi"
        if plan is not None and (plan.kind == "aumid" or msix):
            caps.discard(Capability.SECOND_INSTANCE)
        else:  # paketli uygulama kabukla başlatılır: ortamı değiştirilemez
            caps.add(Capability.NETWORK_PROXY)
        # Orkestratör yetenekleri kurulumdan ÖNCE okur: guard'ın kurulacağı koşul (setup ile aynı) yeter.
        # Guard yine de kurulamazsa tema komutu NO_GUARD ile reddedilir.
        if self._wer_guard is not None or win32.IS_WINDOWS or self._wer_guard_factory is not None:
            caps.add(Capability.THEME_CHANGE)
        return frozenset(caps)

    def preflight(self) -> PreflightReport:
        checks: list[PreflightCheck] = []
        checks.extend(
            PreflightCheck(
                name="guard",
                ok=False,
                severity="blocker",
                detail=f"önceki koşunun Windows ayarları ya da kurduğu paket geri alınmamış: {run}",
                fix_hint=f"aegis doctor --restore {run}",
            )
            for run in self.unrestored_runs
        )
        if not win32.IS_WINDOWS:
            checks.append(
                PreflightCheck(
                    name="windows",
                    ok=False,
                    severity="blocker",
                    detail="Windows sürücüsü yalnızca Windows'ta çalışır",
                )
            )
        if self.cfg.isolation == "none" and not self.allow_unisolated:
            checks.append(
                PreflightCheck(
                    name="isolation",
                    ok=False,
                    severity="blocker",
                    detail="Yalıtımsız Windows koşusu açık onay gerektirir",
                    fix_hint="--allow-unisolated",
                )
            )
        if self.cfg.isolation in {"sandbox", "hyperv"}:
            checks.append(
                PreflightCheck(
                    name="isolation",
                    ok=False,
                    severity="blocker",
                    detail=f"isolation: {self.cfg.isolation} W11/W12 kapsamında desteklenmiyor",
                )
            )
        if self.cfg.isolation == "remote":
            checks.append(
                PreflightCheck(
                    name="isolation",
                    ok=False,
                    severity="blocker",
                    detail="remote yalıtımı yerel sürücüde kullanılamaz; --driver-endpoint kullanın",
                )
            )
        if self.cfg.isolation == "none" and self.allow_unisolated:
            checks.append(
                PreflightCheck(
                    name="desktop",
                    ok=True,
                    severity="warning",
                    detail="Koşu boyunca fare ve klavyeyi kullanmayın; araç gerçek masaüstüne girdi gönderir",
                )
            )
        session_checks: list[PreflightCheck] = []
        try:
            info = environment.detect()
            summary = (
                f"{info.version_name} build {info.build}; {info.arch}; "
                f"yönetici={info.is_admin}; DPI={info.dpi}"
            )
            if info.session == "rdp":
                session_checks.append(
                    PreflightCheck(
                        name="session",
                        ok=True,
                        severity="warning",
                        detail=(
                            "RDP oturumu algılandı; RDP penceresi küçültülürse girdi ve ekran görüntüsü"
                            " çalışmaz"
                        ),
                    )
                )
            if getattr(info, "screen_locked", None) is True:
                session_checks.append(
                    PreflightCheck(
                        name="screen_lock",
                        ok=False,
                        severity="blocker",
                        detail="Windows ekranı kilitli; etkileşimli masaüstü açılmadan koşu başlatılamaz",
                    )
                )
        except Exception as exc:
            summary = f"Windows ortamı okunamadı: {exc}"
        if win32.IS_WINDOWS and self.target_exe is not None:
            try:
                if win32.exe_requires_admin(self.target_exe):
                    session_checks.append(
                        PreflightCheck(
                            name="uac",
                            ok=True,
                            severity="warning",
                            detail=(
                                "Hedef uygulama manifestinde requireAdministrator var; yönetici olmayan araç"
                                " UIPI nedeniyle girdi gönderemez"
                            ),
                            fix_hint="Aracı yönetici olarak çalıştırın",
                        )
                    )
            except Exception:
                pass
        checks.append(PreflightCheck(name="environment", ok=True, severity="info", detail=summary))
        checks.extend(session_checks)
        return PreflightReport(checks=tuple(checks))

    def device_info(self) -> DeviceInfo:
        info = environment.detect()
        _, _, width, height = win32.virtual_screen()
        return DeviceInfo(
            platform=Platform.WINDOWS,
            device_id="windows-local",
            os_version=f"{info.version_name} ({info.build})",
            api_level=info.build,
            model=info.edition,
            abi=info.arch,
            screen_width=width,
            screen_height=height,
            is_emulator=False,
        )

    def setup(self, target: TargetSpec, network: NetworkSpec | None) -> AppInfo:
        self._network = network
        self.target = target
        self._setup_time = self._wall()
        win32.set_dpi_awareness()
        plan = resolve_launch(
            target.artifact_path, target.app_id, self.cfg.launch, allow_install=self.allow_install
        )
        if plan.kind == "installer":
            self._package = installer.install(plan.source, target.app_id, self.run_dir / "kurulum")
            plan = self._package.plan
        try:
            return self._setup_plan(plan)
        except BaseException:
            self._uninstall_package()
            raise

    def _uninstall_package(self) -> None:
        """(W11) Yalnız bu koşunun kurduğu paketi kaldırır."""
        package, self._package = self._package, None
        if package is None:
            return
        try:
            package.uninstall()
        except Exception as exc:
            self._notices.append({"name": "uninstall_failed", "error": str(exc)[:300]})

    def _setup_plan(self, plan: LaunchPlan) -> AppInfo:
        self.plan = plan
        self._entry_points = None
        proc = AppProcess(plan, self.run_dir / "work")
        self.proc = proc
        existing = proc.preexisting()
        if existing:
            raise InstallFailed(
                f"uygulamanın açık bir örneği var: pid {existing[0]}; kapatıp yeniden deneyin"
            )
        self._can_manage_process = True
        self._configure_chromium_accessibility(plan)
        proc.prepare()
        try:
            if win32.IS_WINDOWS or self._dbwin_factory is not None:
                capture = self._dbwin_factory() if self._dbwin_factory else DebugOutputCapture()
                self._dbwin = capture
                if not capture.start():
                    self._notices.append({"name": "dbwin_unavailable", "reason": capture.reason})
            if win32.IS_WINDOWS or self._eventlog_factory is not None:
                try:
                    reader = self._eventlog_factory() if self._eventlog_factory else EventLogReader()
                    reader.initialize()
                    self._eventlog = reader
                except Exception as exc:
                    self._notices.append({"name": "eventlog_init_failed", "error": str(exc)[:300]})
            if win32.IS_WINDOWS or self._wer_guard_factory is not None:
                guard = (
                    self._wer_guard_factory(self.run_dir / "windows_state_guard.json")
                    if self._wer_guard_factory
                    else WindowsRegistryGuard(self.run_dir / "windows_state_guard.json")
                )
                self._wer_guard = guard
                try:
                    notice = guard.suppress_wer_ui()
                    if notice is not None:
                        self._notices.append(notice)
                except Exception as exc:
                    self._notices.append({"name": "wer_ui_suppress_failed", "error": str(exc)[:300]})
                if plan.exe is not None:
                    try:
                        is_admin = bool(win32.self_elevated()) if win32.IS_WINDOWS else False
                    except Exception:
                        is_admin = False
                    notice = guard.configure_local_dumps(
                        plan.exe.name, self.run_dir / "dumps", is_admin=is_admin
                    )
                    if notice is not None:
                        self._notices.append(notice)
                self._snapshot_entry_point_trees(guard, self.entry_points())
            api: StressApi = self._stress_api if self._stress_api is not None else WinStressApi()
            theme_setter = GuardThemeSetter(self._wer_guard) if self._wer_guard is not None else None
            self.stress_ops = WinStressOps(
                api,
                self.cfg.stress,
                self._wer_guard,
                self.clock,
                theme_setter,
            )
            uia = self.uia_factory(self.cfg.ui.read_timeout_ms)
            self.uia = uia
            self.performer = WinInputPerformer(
                proc,
                uia,
                self.cfg,
                self.clock,
                self.launch,
                self.reset_app_state,
                self._note_back_close,
                self._relaunch_with,
                self.entry_points,
                stress_ops=self.stress_ops,
                kill_background=self._kill_background,
                capabilities=self.capabilities,
            )
        except BaseException:
            if self._wer_guard is not None:
                self._wer_guard.restore_all()
            if proc.plan.kind == "portable":
                proc.remove_copy()
            raise
        exe_name = plan.exe.name if plan.exe else plan.app_name
        app_info = AppInfo(
            app_id=plan.aumid or plan.app_name,
            version_name=None,
            launcher_entry=exe_name,
        )
        self._app_info = app_info
        return app_info

    def launch(self) -> None:
        self._death_reported = False
        self._reset_hang()
        self._last_hang_probe = None
        self._last_target_hwnd = None
        self._last_target_window_name = ""
        proc = self._require_proc()
        args = self.target.launch_args if self.target else ()
        pid = self._launch_proc(proc, args)
        self._known_pids = {pid}
        self._past_pids.add(pid)
        window = proc.wait_window(LAUNCH_WINDOW_TIMEOUT_S)
        if window is None:
            code = proc.exit_code()
            if code is not None:
                info = ntstatus.describe(code)
                if info.kind in {"managed_crash", "native_crash", "abort"}:
                    return
                if not proc.alive():  # başlatıcı çıkmış ama devrettiği süreç yaşıyorsa sorun gecikmedir
                    raise DriverError(f"Uygulama pencere açmadan çıktı (çıkış kodu {info.code_hex})")
            raise DriverError(f"Uygulama penceresi {LAUNCH_WINDOW_TIMEOUT_S:.0f} saniye içinde açılmadı")
        self._last_target_hwnd = window.hwnd
        self._last_target_window_name = window.title
        if win32.process_elevated(window.pid) and not win32.self_elevated():
            raise DriverError("Yönetici olarak çalışan uygulamaya UIPI nedeniyle girdi gönderilemez")
        if not self._activate_with_retry(window.hwnd):
            self._notices.append({"name": "activate_failed"})

    def _activate_with_retry(self, hwnd: int, timeout_s: float = 3.0, interval_s: float = 0.3) -> bool:
        deadline = self.clock.now() + timeout_s
        while True:
            if win32.activate(hwnd):
                return True
            remaining = deadline - self.clock.now()
            if remaining <= 0:
                return False
            self.clock.sleep(min(interval_s, remaining))

    def get_screen(self) -> ScreenState:
        """Okuma sırasında pencere kapanırsa (diyalog kapandı, uygulama çıktı) ön plan yeniden okunur; yine
        okunamazsa hedef dışı, ağaçsız bir ekran döner. UIA zaman aşımı yükselir."""
        self._require_proc()
        for attempt in range(WINDOW_GONE_RETRIES):
            try:
                return self._read_screen_once()
            except WindowGone:
                if attempt + 1 < WINDOW_GONE_RETRIES:
                    self.clock.sleep(WINDOW_GONE_SETTLE_S)
            except DriverTimeout:
                anr = self._check_hang()
                if anr is not None:
                    self._events.append(anr)
                raise
        screen = ScreenState(
            screen_hash="s:nowindow",
            abstraction_level=1,
            foreground_app="",
            window_name="",
            is_target_app=False,
            elements=(),
            tree_available=False,
            captured_at=self.clock.now(),
        )
        self._last_screen = screen
        return screen

    def _read_screen_once(self) -> ScreenState:
        fg = win32.foreground_window()
        info = win32.window_info(fg) if fg else None
        proc = self._require_proc()
        pids = proc.pids()
        self._known_pids.update(pids)
        self._past_pids.update(pids)
        if info and window_owned(info, pids) and not target_on_screen(info, proc):
            info = self._wait_visible(proc)
        if info and window_owned(info, pids):
            current = info
            self._last_target_hwnd = current.hwnd
            for _ in range(3):
                raw = self._require_uia().read_window(
                    current.hwnd,
                    max_depth=self.cfg.ui.max_depth,
                    max_elements=self.cfg.ui.max_elements,
                )
                result = tree.to_elements(
                    raw, max_depth=self.cfg.ui.max_depth, max_elements=self.cfg.ui.max_elements
                )
                reason = result.partial_reason
                has_skipped = raw.skipped_children > 0
                if reason or has_skipped:
                    partial_key = (reason, has_skipped)
                    if partial_key != self._partial_key:
                        if has_skipped:
                            self._notices.append(
                                {
                                    "name": "ui_tree_partial",
                                    "reason": reason or "child_error",
                                    "skipped": raw.skipped_children,
                                    "nodes_read": raw.nodes_read,
                                }
                            )
                        else:
                            self._notices.append({"name": "ui_tree_partial", "reason": reason})
                    self._partial_key = partial_key
                else:
                    self._partial_key = None
                name = tree.window_name(raw.root)
                self._last_target_window_name = name
                dialog = dialogs.classify(current, is_target=True, root=raw.root)
                if dialog and dialog.kind is dialogs.WinDialogKind.FILE_DIALOG:
                    if current.hwnd not in self._dialogs_seen:
                        self._dialogs_seen.add(current.hwnd)
                        self._events.append(self._dialog_event(dialog, other_app=False))
                    if not self._ensure_foreground():
                        break
                    from aegis.drivers.windows import keys

                    win32.send_key_events(keys.combo_events("escape"))
                    fg = win32.foreground_window()
                    updated = win32.window_info(fg) if fg else None
                    if updated is not None and window_owned(updated, pids):
                        current = updated
                    continue
                elements = result.elements
                if self._flutter_tree_pending(current.hwnd, raw, elements):
                    self.clock.sleep(FLUTTER_TREE_POLL_S)
                    return self._read_screen_once()
                if self._maybe_enable_chromium_accessibility(raw, elements):
                    return self._read_screen_once()
                if self._maybe_enable_java_access_bridge(current, pids, elements):
                    return self._read_screen_once()
                if not tree.has_actionable(elements):
                    elements = self._java_elements(current.hwnd) or elements
                parts = [current.process_name, name]
                occurrences: dict[str, int] = {}
                for element in elements:
                    if not (element.clickable or element.editable):
                        continue
                    key = f"{element.locator.class_name}#{element.locator.resource_id or ''}"
                    occurrences[key] = occurrences.get(key, 0) + 1
                    parts.append(f"{key}x{min(occurrences[key], 3)}")
                digest = hashlib.sha1("|".join(parts).encode("utf-8")).hexdigest()[:8]
                screen = ScreenState(
                    screen_hash=f"s:{digest}",
                    abstraction_level=1,
                    foreground_app=current.process_name,
                    window_name=name,
                    is_target_app=True,
                    elements=elements,
                    # (W9, ADR 0047 §3) Çerçeve ağaçtan atıldı; etkileşimli öğe yoksa ekran kör moddadır.
                    tree_available=tree.has_actionable(elements),
                    secure_window=name in self._secure_windows,
                    captured_at=self.clock.now(),
                    viewport=_viewport(current),
                )
                self._last_screen = screen
                return screen
        if info:
            dialog = dialogs.classify(info, is_target=False)
            if info.hwnd not in self._dialogs_seen:
                self._dialogs_seen.add(info.hwnd)
                if dialog:
                    self._events.append(self._dialog_event(dialog, other_app=bool(proc.windows())))
        name = info.class_name if info else ""
        screen = ScreenState(
            screen_hash="s:foreign",
            abstraction_level=1,
            foreground_app=info.process_name if info else "",
            window_name=name,
            is_target_app=False,
            elements=(),
            tree_available=False,
            captured_at=self.clock.now(),
        )
        self._last_screen = screen
        return screen

    def _wait_visible(self, proc: AppProcess) -> WindowInfo | None:
        """Hedefin görünür penceresi kalmadı: geçiş anı olabilir, kısa süre beklenir. Sürerse ekranda
        hedef yoktur (None) ve kurtarma merdiveni uygulamayı geri getirir."""
        info: WindowInfo | None = None
        for _ in range(HIDDEN_WINDOW_RETRIES):
            self.clock.sleep(HIDDEN_WINDOW_SETTLE_S)
            fg = win32.foreground_window()
            info = win32.window_info(fg) if fg else None
            if info is None or not window_owned(info, proc.pids()) or target_on_screen(info, proc):
                return info
        self._notices.append({"name": "target_window_hidden", "window": info.class_name if info else ""})
        return None

    def _dialog_event(self, dialog: dialogs.WinDialog, other_app: bool) -> DeviceEvent:
        return DeviceEvent(
            type=DeviceEventType.SYSTEM_DIALOG,
            timestamp=self.clock.now(),
            summary=f"Windows penceresi: {dialog.kind.value}",
            metadata={
                "dialog": dialog.kind.value,
                "process": dialog.process_name,
                "title": dialog.title,
                "other_app": other_app,
            },
        )

    def _ensure_foreground(self) -> bool:
        proc = self._require_proc()
        fg = win32.foreground_window()
        info = win32.window_info(fg) if fg else None
        if info and target_on_screen(info, proc):
            return True
        windows = proc.windows()
        if windows:
            win32.activate(windows[0].hwnd)
        fg = win32.foreground_window()
        info = win32.window_info(fg) if fg else None
        return bool(info and target_on_screen(info, proc))

    def capture_screenshot(self, dest: Path) -> Path:
        proc = self._require_proc()
        fg = win32.foreground_window()
        info = win32.window_info(fg) if fg else None
        window = info if info and window_owned(info, proc.pids()) else next(iter(proc.windows()), None)
        if window is None:
            return self._placeholder_shot(dest)
        try:
            path, black = screenshot.capture_window(window.hwnd, dest)
        except DriverError:  # pencere yakalanırken kapandı
            return self._placeholder_shot(dest)
        if black:
            self._secure_windows.add(self._last_screen.window_name if self._last_screen else window.title)
        return path

    @staticmethod
    def _placeholder_shot(dest: Path) -> Path:
        """Hedefin penceresi yokken (uygulama çıktı/çöktü) 1×1 siyah PNG. Yabancı pencere ya da kullanıcının
        masaüstü YAKALANMAZ; motor bunu yalnızca ağaçsız ekranın algısal hash'i için kullanır."""
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(screenshot.encode_png(1, 1, b"\x00\x00\x00\xff"))
        return dest

    def collect_telemetry(self) -> TelemetrySnapshot:
        proc = self._require_proc()
        pids = proc.pids()
        self._known_pids.update(pids)
        self._past_pids.update(pids)
        rows: list[psutil.Process] = []
        cpu = 0.0
        memory = 0
        rss = 0
        threads = 0
        handles = 0
        gdi_objects = 0
        user_objects = 0
        for process_id in sorted(pids):
            try:
                p = psutil.Process(process_id)
                m = p.memory_info()
                proc_memory = int(getattr(m, "private", m.rss))
                proc_rss = m.rss
                proc_threads = p.num_threads()
                proc_cpu = sum(p.cpu_times()[:2])
                num_handles = getattr(p, "num_handles", None)
                proc_handles = int(num_handles()) if callable(num_handles) else 0
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
            memory += proc_memory
            rss += proc_rss
            threads += proc_threads
            cpu += proc_cpu
            handles += proc_handles
            rows.append(p)
            try:
                gui = win32.gui_resources(process_id)
            except (DriverError, OSError):
                gui = None
            if gui is not None:
                gdi_objects += gui[0]
                user_objects += gui[1]
        now = time.perf_counter()
        cpu_value: float | None = None
        if self._cpu_previous:
            old_time, old_cpu = self._cpu_previous
            cpu_value = max(0, (cpu - old_cpu) / (now - old_time) * 100) if now > old_time else 0
        self._cpu_previous = (now, cpu)
        fg = win32.foreground_window()
        window = win32.window_info(fg) if fg else None
        owned = bool(window and window_owned(window, pids))
        pid = self._started_pid() or (min(pids) if pids else None)
        ui_cpu = self._ui_thread_cpu(window if owned else None, pids, now)
        return TelemetrySnapshot(
            timestamp=self.clock.now(),
            process_alive=bool(pids),
            pid=pid,
            in_foreground=owned,
            cpu_percent=cpu_value,
            memory_kb=memory // 1024,
            metrics={
                "rss_kb": rss / 1024,
                "threads": float(threads),
                "processes": float(len(rows)),
                "handles": float(handles),
                "gdi_objects": float(gdi_objects),
                "user_objects": float(user_objects),
                **({"main_thread_cpu_percent": ui_cpu} if ui_cpu is not None else {}),
            },
        )

    def _ui_thread_cpu(self, window: WindowInfo | None, pids: Iterable[int], now: float) -> float | None:
        """(W9b) Hedef pencerenin sahibi olan UI iş parçacığının CPU'su, tek çekirdeğe göre yüzde.

        `cpu_percent` sürecin bütün iş parçacıklarının toplamıdır (JVM'in GC/JIT iş parçacıkları dahil);
        PERF-CPU-001 "UI kilitlenmesi" der ve varsa bu ölçüyü kullanır. İki örnek aynı iş parçacığında
        alınmadıysa ölçü verilmez."""
        if window is None and self._last_target_hwnd is not None:
            last = win32.window_info(self._last_target_hwnd)
            window = last if last is not None and window_owned(last, set(pids)) else None
        tid = win32.window_thread_id(window.hwnd) if window is not None else 0
        if window is None or not tid:
            self._ui_cpu_previous = None
            return None
        try:
            spent = next(
                (t.user_time + t.system_time for t in psutil.Process(window.pid).threads() if t.id == tid),
                None,
            )
        except (psutil.NoSuchProcess, psutil.AccessDenied, OSError):
            spent = None
        if spent is None:
            self._ui_cpu_previous = None
            return None
        previous, self._ui_cpu_previous = self._ui_cpu_previous, (tid, now, spent)
        if previous is None or previous[0] != tid or now <= previous[1]:
            return None
        return round(max(0.0, (spent - previous[2]) / (now - previous[1]) * 100), 1)

    def _started_pid(self) -> int | None:
        process = self.proc
        successor: int | None = getattr(process, "successor_pid", None)
        if successor is not None:
            return successor
        return getattr(getattr(process, "_popen", None), "pid", None) if process else None

    def drain_events(self) -> list[DeviceEvent]:
        result, self._events = self._events, []
        result.extend(self._log_match_events())
        proc = self.proc
        if proc and not self._closing:
            alive = proc.pids()
            excluded = dict(getattr(proc, "identity_excluded", {}))
            for pid in sorted(set(excluded) - self._excluded_reported):
                # Pid'i devralan ya da bayat ppid'li süreç: oluşturulma zamanı onu hedef dışı bıraktı (W9).
                self._notices.append({"name": "pid_identity_excluded", "pid": pid, "image": excluded[pid]})
            self._excluded_reported |= set(excluded)
            if not alive and self._hang_pending is not None:
                pending, self._hang_pending = self._hang_pending, None  # takılıyken öldü: sonuç bilinmiyor
                result.append(self._hang_event(pending, self.clock.now(), recovered=None))
            if alive:
                anr = self._check_hang()
                if anr is not None:
                    result.append(anr)
            elif not self._death_reported:
                code = proc.exit_code()
                now = time.monotonic()
                if (
                    self._closed_by_back
                    and now - self._closed_by_back < 5
                    and code is not None
                    and 0 <= code <= APP_CHOSEN_EXIT_MAX
                ):
                    # BACK pencereyi kapattı; uygulamanın kendi seçtiği kodla çıkışı (ör. 2) kapat
                    # düğmesindeki gibi beklenen çıkıştır (W9). NTSTATUS çökme kodları bu aralığın dışında.
                    self._notices.append({"name": "app_closed_by_back", "exit_code": code})
                    self._closed_by_back = 0
                    self._death_reported = True
                elif (
                    self._closed_by_user
                    and now - self._closed_by_user < 5
                    and code is not None
                    and 0 <= code <= APP_CHOSEN_EXIT_MAX
                ):
                    # Kapat/Çık düğmesinden sonra uygulamanın kendi seçtiği kodla çıkışı: beklenen çıkış.
                    self._notices.append({"name": "app_closed_by_user", "exit_code": code})
                    self._closed_by_user = 0
                    self._death_reported = True
                elif code is not None:
                    self._death_reported = True
                    result.extend(self._exit_events(code))
        return sorted(result, key=lambda event: event.timestamp)

    def watch_strings(self, values: tuple[str, ...]) -> None:
        self._watch_values = tuple(dict.fromkeys(v for v in values if v))

    def drain_log_lines(self) -> list[AppLogLine]:
        lines, self._log_lines = self._log_lines, []
        return lines

    def _log_match_events(self) -> list[DeviceEvent]:
        """DBWIN ve Event Log metinlerinde izlenen değerler → `LOG_MATCH` (ADR 0044 §4)."""
        out: list[DeviceEvent] = []
        pids = set(self.proc.pids()) if self.proc is not None else set()
        self._past_pids |= pids
        if self._dbwin is not None:
            images: dict[int, str] = {}
            for pid, line in self._dbwin.drain():
                own = self._own_pid(pid, pids)
                if own and line:
                    self._log_lines.append(AppLogLine(timestamp=self.clock.now(), text=line[:LOG_LINE_MAX]))
                for value in (v for v in self._watch_values if v in line):
                    if pid not in images:
                        images[pid] = self._image_name(pid)
                    out.append(self._log_match(value, line, pid, images[pid], own, "debug_output"))
            del self._log_lines[:-LOG_LINES_KEPT]
        now = time.monotonic()
        if self._eventlog is not None and self._watch_values and now >= self._next_eventlog_text_poll:
            self._next_eventlog_text_poll = now + EVENTLOG_TEXT_POLL_S
            names = self._own_names()
            for _record_id, provider, ev_pid, text, value in self._eventlog.poll_text(self._watch_values):
                own = self._own_pid(ev_pid, pids) or any(n in provider.casefold() for n in names)
                out.append(self._log_match(value, text, ev_pid, provider, own, "eventlog"))
        return out

    def _own_pid(self, pid: int | None, pids: set[int]) -> bool:
        """Süreç hedefin mi? Satır, yazan süreç kapandıktan sonra da okunabilir (yeniden başlatma): hedefin
        eski süreci sayılır, PID'i bu arada başka bir programa geçmediyse."""
        if pid is None or pid in pids:
            return pid is not None
        return pid in self._past_pids and self._image_name(pid).casefold() in {"", *self._own_names()}

    def _log_match(
        self, value: str, line: str, pid: int | None, tag: str, own: bool, channel: str
    ) -> DeviceEvent:
        return DeviceEvent(
            type=DeviceEventType.LOG_MATCH,
            timestamp=self.clock.now(),
            pid=pid,
            summary=f"{channel}: izlenen değer görüldü ({tag or 'etiketsiz'})",
            raw=line[:LOG_LINE_MAX],
            metadata={"value": value, "tag": tag, "own": own, "channel": channel},
        )

    def _own_names(self) -> set[str]:
        plan = self.plan
        if plan is None:
            return set()
        names = {plan.app_name.casefold()}
        if plan.exe is not None:
            names |= {plan.exe.name.casefold(), plan.exe.stem.casefold()}
        return {n for n in names if n}

    @staticmethod
    def _image_name(pid: int) -> str:
        try:
            return win32.process_image_name(pid) if win32.IS_WINDOWS else ""
        except Exception:
            return ""

    def _check_hang(self) -> DeviceEvent | None:
        if self.proc is None or self._closing or not win32.IS_WINDOWS:
            return None
        probe_start = self.clock.now()
        if (
            self._last_hang_probe is not None
            and (probe_start - self._last_hang_probe) < HANG_PROBE_MIN_INTERVAL_S
        ):
            return None
        pids = self.proc.pids()
        if not pids:
            return None
        fg = win32.foreground_window()
        fg_info = win32.window_info(fg) if fg else None
        target = fg_info if fg_info and window_owned(fg_info, pids) else None
        if target is None and self._last_target_hwnd is not None:
            last_info = win32.window_info(self._last_target_hwnd)
            if last_info and window_owned(last_info, pids):
                target = last_info
        if target is None:
            windows = self.proc.windows()
            target = windows[0] if windows else None
        if target is None:
            return None
        hung_api = win32.is_hung(target.hwnd)
        responsive = (
            False if hung_api else win32.send_message_timeout_null(target.hwnd, HANG_PROBE_TIMEOUT_MS)
        )
        smt_timed_out = not hung_api and not responsive
        probe_end = self.clock.now()
        self._last_hang_probe = probe_end
        if not hung_api and responsive:
            pending = self._hang_pending
            self._hang_pending = None
            self._hang_since = None
            self._hang_reported = False
            return self._hang_event(pending, probe_end, recovered=True) if pending is not None else None
        if self._hang_since is None:
            self._hang_since = probe_start
        duration_s = probe_end - self._hang_since
        if hung_api:
            duration_s = max(duration_s, HANG_THRESHOLD_S)
        if (hung_api or duration_s >= HANG_THRESHOLD_S) and not self._hang_reported:
            # (W9b) Takılma hemen bildirilmez: düzelince ya da HANG_CONFIRM_S dolunca süresiyle bildirilir.
            # IsHungAppWindow doğruysa pencere en az 5 sn mesaj işlememiştir; başlangıç ona göre geri alınır.
            self._hang_reported = True
            start = min(self._hang_since, probe_end - HANG_THRESHOLD_S) if hung_api else self._hang_since
            self._hang_pending = _PendingHang(
                start=start,
                qualified_at=probe_end,
                pid=target.pid,
                hwnd=target.hwnd,
                window_name=self._last_target_window_name or target.title or target.class_name,
                is_hung=hung_api,
                send_message_timeout=smt_timed_out,
                action=next((a for a in reversed(self._recent_actions) if a[0] <= start + 0.5), None),
            )
            return None
        pending = self._hang_pending
        if pending is not None and probe_end - pending.start >= HANG_CONFIRM_S:
            self._hang_pending = None
            return self._hang_event(pending, probe_end, recovered=False)
        return None

    def _reset_hang(self) -> None:
        """Süreç kapatıldı ya da yeniden başlatıldı: bekleyen takılma sonucu bilinmeden bildirilir."""
        pending, self._hang_pending = self._hang_pending, None
        if pending is not None:
            self._events.append(self._hang_event(pending, self.clock.now(), recovered=None))
        self._hang_since = None
        self._hang_reported = False

    @staticmethod
    def _hang_event(pending: _PendingHang, end: float, *, recovered: bool | None) -> DeviceEvent:
        duration_s = max(end - pending.start, HANG_THRESHOLD_S)
        name = pending.window_name
        action = pending.action
        return DeviceEvent(
            type=DeviceEventType.ANR,
            timestamp=pending.qualified_at,
            pid=pending.pid,
            summary=f"Uygulama yanıt vermiyor ({name}, {duration_s:.1f} sn)",
            metadata={
                "source": "win32_hung",
                "duration_s": round(duration_s, 2),
                "recovered": recovered,
                "is_hung": pending.is_hung,
                "send_message_timeout": pending.send_message_timeout,
                "hwnd": pending.hwnd,
                "window_name": name,
                "activity": name,
                "reason": f"Window not responding ({duration_s:.1f}s)",
                "after_action": action[1] if action else "",
                "after_stress": action[2] if action else "",
                "after_command": action[3] if action else "",
                "since_action_s": round(pending.start - action[0], 2) if action else None,
            },
        )

    def _exit_events(self, code: int) -> list[DeviceEvent]:
        info = ntstatus.describe(code)
        ts = self.clock.now()
        pid = self._started_pid() or (max(self._known_pids) if self._known_pids else None)
        out: list[DeviceEvent] = [
            DeviceEvent(
                type=DeviceEventType.EXIT_INFO,
                timestamp=ts,
                pid=pid,
                summary=f"Çıkış bilgisi: {info.name} ({info.code_hex})",
                metadata={
                    "source": "exit_code",
                    "exit_code": code,
                    "exit_code_hex": info.code_hex,
                    "exit_name": info.name,
                    "exit_kind": info.kind,
                    "exit_reason": info.name,
                },
            )
        ]
        if info.kind in {"clean", "rejected"}:
            return out
        if info.kind == "managed_crash":
            found = self._wait_eventlog({1026, 1000}, prefer_id=1026)
            ev_1026, ev_1000 = found.get(1026), found.get(1000)
            if ev_1026 is not None:
                raw = ev_1026.text[:65536]
                exc_name = extract_dotnet_exception(ev_1026.text) or info.name
                meta_ev: dict[str, Any] = {
                    "source": "eventlog",
                    "confirmed_by": ["exit_code", "eventlog"],
                    "event_id": 1026,
                    "event_record_id": ev_1026.record_id,
                    "stack_format": "dotnet",
                }
            elif ev_1000 is not None:
                loc = f"{ev_1000.module}+{ev_1000.offset}" if ev_1000.module else ev_1000.text
                raw = f"{loc}\n{ev_1000.text}".strip()[:65536]
                exc_name = info.name
                meta_ev = {
                    "source": "eventlog",
                    "confirmed_by": ["exit_code", "eventlog"],
                    "event_id": 1000,
                    "event_record_id": ev_1000.record_id,
                }
            else:
                raw = f"{info.name} ({info.code_hex})"
                exc_name = info.name
                meta_ev = {"source": "exit_code", "confirmed_by": ["exit_code"]}
            out.append(
                DeviceEvent(
                    type=DeviceEventType.CRASH_MANAGED,
                    timestamp=ts,
                    pid=pid,
                    summary=f".NET çökmesi: {exc_name} ({info.code_hex})",
                    raw=raw,
                    metadata={
                        **meta_ev,
                        "exit_code": code,
                        "exit_code_hex": info.code_hex,
                        "exit_name": info.name,
                        "exception": exc_name,
                        "root_exception": exc_name,
                    },
                )
            )
            return out
        if info.kind in {"native_crash", "abort"}:
            found = self._wait_eventlog({1000}, prefer_id=1000)
            ev_1000 = found.get(1000)
            signal_name = info.code_hex if info.name == "UNKNOWN" else info.name
            if ev_1000 is not None:
                mod_off = (
                    f"{ev_1000.module}+{ev_1000.offset}"
                    if ev_1000.module and ev_1000.offset
                    else ev_1000.module
                )
                raw = f"{mod_off} ({info.code_hex})\n{ev_1000.text}".strip()[:65536]
                signal_key = f"{signal_name}|{ev_1000.module.lower()}" if ev_1000.module else signal_name
                meta_ev = {
                    "source": "eventlog",
                    "confirmed_by": ["exit_code", "eventlog"],
                    "event_id": 1000,
                    "event_record_id": ev_1000.record_id,
                    "module": ev_1000.module,
                    "offset": ev_1000.offset,
                }
            else:
                raw = f"{info.name} ({info.code_hex})"
                signal_key = signal_name
                meta_ev = {"source": "exit_code", "confirmed_by": ["exit_code"]}
            if (
                self._flutter_seen
                and code & 0xFFFFFFFF in FLUTTER_CRASH_CODES
                and str(meta_ev.get("module") or FLUTTER_MODULE).lower() == FLUTTER_MODULE
            ):
                meta_ev["flutter_accessibility"] = True
            out.append(
                DeviceEvent(
                    type=DeviceEventType.CRASH_NATIVE,
                    timestamp=ts,
                    pid=pid,
                    summary=f"Native çökme: {info.name} ({info.code_hex})",
                    raw=raw,
                    metadata={
                        **meta_ev,
                        "signal": signal_key,
                        "exit_code": code,
                        "exit_code_hex": info.code_hex,
                        "exit_name": info.name,
                    },
                )
            )
            return out
        out.append(
            DeviceEvent(
                type=DeviceEventType.PROCESS_DIED,
                timestamp=ts,
                pid=pid,
                summary=f"Hedef süreç çıktı: {info.name} ({info.code_hex})",
                metadata={
                    "source": "exit_code",
                    "exit_code": code,
                    "exit_code_hex": info.code_hex,
                    "exit_reason": info.name,
                    "exit_kind": info.kind,
                },
            )
        )
        return out

    def _wait_eventlog(self, wanted_ids: set[int], *, prefer_id: int) -> dict[int, WinEvent]:
        if self._eventlog is None:
            return {}
        exe_names = [
            n
            for n in (
                self.plan.exe.name if self.plan and self.plan.exe else None,
                self.plan.app_name if self.plan else None,
            )
            if n
        ]
        pids = set(self._known_pids)
        started = self._started_pid()
        if started is not None:
            pids.add(started)
        collected: dict[int, WinEvent] = {}
        deadline = self.clock.now() + self._eventlog_wait_s
        prefer_deadline: float | None = None
        while True:
            for ev in self._eventlog.poll(exe_names=exe_names, pids=pids):
                if ev.event_id in wanted_ids:
                    collected[ev.event_id] = ev
            if prefer_id in collected:
                break
            if collected and prefer_deadline is None:
                prefer_deadline = min(deadline, self.clock.now() + 1.5)
            limit = prefer_deadline if prefer_deadline is not None else deadline
            remaining = limit - self.clock.now()
            if remaining <= 0:
                break
            self.clock.sleep(min(0.25, remaining))
        return collected

    def drain_notices(self) -> list[dict[str, Any]]:
        out, self._notices = self._notices, []
        return out

    def scan_storage(self, values: tuple[str, ...]) -> StorageScan:
        """Uygulama veri dizinlerini, taşınabilir kopyayı, %TEMP%'i ve HKCU kayıt defterini tarar."""
        try:
            plan = self.plan or self._initial_plan
            if plan is None:
                return StorageScan(supported=True, error="depolama taraması için hedef planı kurulmamış")
            env = os.environ
            portable_dir: Path | None = None
            if self.proc is not None and self.proc.plan.kind == "portable":
                portable_dir = self.proc.work_dir / "app"
            elif plan.kind == "portable":
                portable_dir = self.run_dir / "work" / "app"
            roots = build_scan_roots(
                self.cfg.privacy_scan_paths,
                plan.app_name,
                env=env,
                portable_dir=portable_dir,
                include_temp=True,
            )
            since = self._setup_time if self._setup_time is not None else self._wall()
            file_scan = scan_files(roots, values, since=since, env=env, exclude_dirs=(self.run_dir,))
            reg_keys = expand_registry_keys(self.cfg.privacy_registry_keys, plan.app_name)
            reg_hits: tuple[StorageHit, ...] = ()
            reg_skipped: tuple[str, ...] = ()
            if reg_keys and (self._registry_backend is not None or win32.IS_WINDOWS):
                backend: ReadOnlyRegistryBackend = (
                    self._registry_backend if self._registry_backend is not None else WinRegReadOnlyBackend()
                )
                reg_res = scan_registry(backend, reg_keys, values)
                reg_hits = reg_res.hits
                reg_skipped = reg_res.skipped
            return StorageScan(
                supported=True,
                files_scanned=file_scan.files_scanned,
                bytes_scanned=file_scan.bytes_scanned,
                skipped=file_scan.skipped + reg_skipped,
                hits=file_scan.hits + reg_hits,
            )
        except Exception as exc:
            return StorageScan(supported=True, error=f"{type(exc).__name__}: {exc}"[:300])

    def reset_app_state(self, level: ResetLevel) -> None:
        proc = self._require_proc()
        plan = self.plan
        if level is ResetLevel.SNAPSHOT:
            raise DriverError("Windows anlık görüntü sıfırlaması desteklenmiyor")
        if level is ResetLevel.RESTART:
            proc.kill()
            self.launch()
            return
        if level is ResetLevel.CLEAR_DATA:
            if not self.supports(Capability.RESET_CLEAR_DATA):
                raise DriverError("CLEAR_DATA bu başlatma biçiminde kullanılamaz")
            proc.kill()
            assert plan is not None
            paths = [
                Path(str(path))
                for path in expand_data_paths(self.cfg.app_data_paths, plan.app_name, os.environ)
            ]
            removed = proc.clear_data(paths)
            self._notices.append({"name": "data_cleared", "paths": [str(path) for path in removed]})
            self.launch()
            return
        if level is ResetLevel.REINSTALL:
            if not self.supports(Capability.RESET_REINSTALL):
                raise DriverError("REINSTALL yalnızca taşınabilir uygulamada kullanılabilir")
            proc.reinstall()
            self.launch()
            return

    def entry_points(self) -> EntryPoints:
        """Kurulum sonrası hedef ikiliye bağlı kayıtlı protokol şemalarını ve dosya türlerini döndürür."""
        if self.plan is None:
            return EntryPoints()
        if self._entry_points is not None:
            return self._entry_points
        reader: surface.ClassesReader = (
            self._classes_reader if self._classes_reader is not None else surface.WinClassesReader()
        )
        try:
            discovered = surface.discover(reader, self.plan.exe, self.plan.package_family)
        except Exception as exc:
            self._notices.append({"name": "entry_points_failed", "error": str(exc)[:300]})
            discovered = EntryPoints()
        self._entry_points = discovered
        return discovered

    def _snapshot_entry_point_trees(self, guard: WindowsRegistryGuard, ep: EntryPoints) -> None:
        if not ep.schemes and not ep.file_types:
            return
        reader: surface.ClassesReader = (
            self._classes_reader if self._classes_reader is not None else surface.WinClassesReader()
        )
        keys: list[str] = []
        seen: set[str] = set()

        def _add_key(name: str) -> None:
            key_path = f"{surface.CLASSES_PATH}\\{name}"
            folded = key_path.casefold()
            if folded not in seen:
                seen.add(folded)
                keys.append(key_path)

        for scheme in ep.schemes:
            _add_key(scheme)
        for ext in ep.file_types:
            _add_key(ext)
            try:
                progids = surface.extension_progids(reader, ext)
            except Exception as exc:
                self._notices.append({"name": "entry_points_failed", "ext": ext, "error": str(exc)[:300]})
                continue
            for progid in progids:
                _add_key(progid)

        for key_path in keys:
            try:
                guard.snapshot_tree("HKCU", key_path)
            except Exception as exc:
                self._notices.append(
                    {
                        "name": "registry_snapshot_failed",
                        "key": f"HKCU\\{key_path}",
                        "error": str(exc)[:300],
                    }
                )

    def _relaunch_with(self, args: Sequence[str], settle_ms: int) -> dict[str, Any]:
        proc = self._require_proc()
        self._closing = True
        try:
            proc.kill()
        finally:
            self._closing = False
        self._death_reported = False
        self._reset_hang()
        self._last_hang_probe = None
        self._last_target_hwnd = None
        self._last_target_window_name = ""
        self._closed_by_back = 0.0
        self._closed_by_user = 0.0

        args_tuple = tuple(args)
        try:
            pid = self._launch_proc(proc, args_tuple)
        except InstallFailed as exc:
            if isinstance(exc.__cause__, OSError):
                raise exc.__cause__ from exc
            raise OSError(str(exc)) from exc
        self._known_pids = {pid}
        self._past_pids.add(pid)

        deadline = self.clock.now() + max(0, settle_ms) / 1000.0
        exited = False
        exit_code: int | None = None
        while True:
            pids = proc.pids()
            self._known_pids.update(pids)
            self._past_pids.update(pids)
            if not pids:
                exited = True
                exit_code = proc.exit_code()
                break
            remaining = deadline - self.clock.now()
            if remaining <= 0:
                break
            self.clock.sleep(min(0.1, remaining))

        has_window = False
        if not exited:
            windows = proc.windows()
            if windows:
                window = windows[0]
                has_window = True
                self._last_target_hwnd = window.hwnd
                self._last_target_window_name = window.title
                if not self._activate_with_retry(window.hwnd):
                    self._notices.append({"name": "activate_failed"})

        exit_kind = ntstatus.describe(exit_code).kind if exited and exit_code is not None else None
        return {
            "pid": pid,
            "exited": exited,
            "exit_code": exit_code,
            "exit_kind": exit_kind,
            "window": has_window,
            "args_chars": sum(len(item) for item in args_tuple),
        }

    def perform(self, action: Action) -> ActionResult:
        if self.performer is None:
            raise DriverError("Windows sürücüsü kurulmamış")
        # (W9b) ANR olayına "hangi aksiyondan sonra" bilgisi için.
        self._recent_actions.append(
            (
                self.clock.now(),
                action.type.value,
                str(action.params.get("stress") or ""),
                str(action.params.get("command") or ""),
            )
        )
        screen = self._last_screen
        if screen is None:
            no_screen_action = (
                action.type in {ActionType.OPEN_DEEP_LINK, ActionType.START_COMPONENT}
                or (action.type is ActionType.SYSTEM and action.target is None)
                or (
                    action.type is ActionType.FOREGROUND
                    and action.params.get("via") == "recents"
                    and self.proc is not None
                    and not self.proc.pids()
                )
            )
            if no_screen_action:
                screen = ScreenState(
                    screen_hash="s:none",
                    abstraction_level=1,
                    foreground_app="",
                    window_name="",
                    is_target_app=False,
                    elements=(),
                    tree_available=False,
                    captured_at=self.clock.now(),
                )
            else:
                screen = self.get_screen()
        result = self.performer.perform(action, screen)
        target = action.target
        if (
            result.ok
            and target is not None
            # (W9b) Stresin hızlı dokunması da kapat düğmesine basmaktır (ScreenToGif çıkış kodu 2).
            and action.type in {ActionType.TAP, ActionType.LONG_PRESS, ActionType.RAPID_TAP}
            and dialogs.is_close_intent(
                [target.content_desc or "", target.resource_id or "", target.text or ""], screen.window_name
            )
        ):
            self._closed_by_user = time.monotonic()
        return result

    def reconnect(self) -> bool:
        if self.uia:
            self.uia.close()
        uia = self.uia_factory(self.cfg.ui.read_timeout_ms)
        self.uia = uia
        if self.proc:
            self.performer = WinInputPerformer(
                self.proc,
                uia,
                self.cfg,
                self.clock,
                self.launch,
                self.reset_app_state,
                self._note_back_close,
                self._relaunch_with,
                self.entry_points,
                stress_ops=self.stress_ops,
                kill_background=self._kill_background,
                capabilities=self.capabilities,
            )
        return True

    def _kill_background(self) -> None:
        proc = self._require_proc()
        self._closing = True
        try:
            proc.kill()
            self._death_reported = True
        finally:
            self._closing = False

    def teardown(self) -> None:
        if self._torn_down:
            return
        self._closing = True
        if self._dbwin:
            self._dbwin.stop()
        try:
            if self.stress_ops is not None:
                try:
                    self.stress_ops.close()
                except Exception as exc:
                    self._notices.append({"name": "stress_close_failed", "error": str(exc)[:300]})
            if self.proc and self._can_manage_process:
                self.proc.kill()
            if self.uia:
                self.uia.close()
            if self._jab_client:
                self._jab_client.close()
                shutil.rmtree(self.run_dir / "jab", ignore_errors=True)
            if self.proc and self.proc.plan.kind == "portable":
                self.proc.remove_copy()
            if self.proc and (self.proc.pids() or self.proc.windows()):
                self._notices.append({"name": "teardown_incomplete"})
        finally:
            if self._wer_guard is not None:
                errs = self._wer_guard.restore_all()
                if errs:
                    self._notices.append({"name": "wer_restore_failed", "errors": errs})
            # Kayıt defteri kopyası kurulumdan sonra alındı: önce kaldırılsaydı uygulamanın anahtarları geri
            # gelirdi.
            self._uninstall_package()
            self._closing = False
            self._reset_hang()
            self._last_hang_probe = None
            self._torn_down = True

    def release_network(self) -> None:
        """Çalışan sürecin ortamı değiştirilemez; doğrudan bağlantı sonraki başlatmada geçerli olur."""
        self._network = None

    def _require_proc(self) -> AppProcess:
        if self.proc is None:
            raise DriverError("Windows sürücüsü kurulmamış")
        return self.proc

    def _note_back_close(self) -> None:
        self._closed_by_back = time.monotonic()

    def _require_uia(self) -> UiaClient:
        if self.uia is None:
            raise DriverError("UI Automation istemcisi kurulmamış")
        return self.uia

    def _enable_chromium_accessibility(self) -> None:
        self._extra_launch_args = (CHROMIUM_A11Y_FLAG,)
        self._extra_env = {WEBVIEW2_ARGS_ENV: CHROMIUM_A11Y_FLAG}

    def _configure_chromium_accessibility(self, plan: LaunchPlan | None) -> None:
        mode = self.cfg.chromium_accessibility
        if mode == "never":
            self._extra_launch_args = ()
            self._extra_env = {}
            self._chromium_a11y_decided = True
            return
        if mode == "always":
            self._chromium_a11y_decided = True
            if plan is not None and plan.kind == "aumid":
                self._extra_launch_args = ()
                self._extra_env = {}
                self._notices.append(
                    {
                        "name": "chromium_accessibility",
                        "applied": False,
                        "reason": "aumid",
                    }
                )
            else:
                self._enable_chromium_accessibility()
            return
        self._extra_launch_args = ()
        self._extra_env = {}
        self._chromium_a11y_decided = False

    def _effective_launch_args(self, args: Sequence[str], plan: LaunchPlan | None) -> tuple[str, ...]:
        base = tuple(args)
        if not self._extra_launch_args or (plan is not None and plan.kind == "aumid"):
            return base
        extra = tuple(arg for arg in self._extra_launch_args if arg not in base)
        return (*extra, *base)

    def _launch_proc(self, proc: AppProcess, args: Sequence[str]) -> int:
        plan: LaunchPlan | None = self.plan if self.plan is not None else getattr(proc, "plan", None)
        if self.cfg.chromium_accessibility == "always" and not self._chromium_a11y_decided:
            self._configure_chromium_accessibility(plan)
        launch_args = self._effective_launch_args(args, plan)
        packaged = plan is not None and plan.kind == "aumid"
        proxy_env: dict[str, str] = {}
        if self._network is not None and packaged:
            self._notices.append({"name": "network_not_applied", "reason": "aumid"})
            self._network = None
        elif self._network is not None:
            proxy_args, proxy_env = app_proxy.proxy_launch(self._network, plan.exe if plan else None)
            launch_args = (*proxy_args, *launch_args)
        launch_env = app_proxy.merge_env(proxy_env, self._extra_env, self._java_env)
        if launch_env and not packaged:
            return proc.launch(launch_args, env=launch_env)
        return proc.launch(launch_args)

    def _maybe_enable_java_access_bridge(
        self, current: WindowInfo, pids: Iterable[int], elements: Sequence[UIElement]
    ) -> bool:
        if (
            self._java_a11y_decided
            or self.cfg.java_access_bridge != "auto"
            or not jab.is_awt_window(current.class_name)
            or tree.has_actionable(tuple(elements))
        ):
            return False
        self._java_a11y_decided = True
        home = jab.java_home_of(pids)
        if home is None:
            self._notices.append(
                {"name": "java_access_bridge", "applied": False, "reason": "java_home_not_found"}
            )
            return False
        reason = jab.bridge_support(home)
        if reason:
            self._notices.append({"name": "java_access_bridge", "applied": False, "reason": reason})
            return False
        proc = self._require_proc()
        plan: LaunchPlan | None = self.plan if self.plan is not None else getattr(proc, "plan", None)
        if plan is not None and plan.kind == "aumid":
            self._notices.append({"name": "java_access_bridge", "applied": False, "reason": "aumid"})
            return False
        try:
            # DLL uygulamanın kopyasından yüklenirse kopya silinemez (REINSTALL, teardown).
            dll = self.run_dir / "jab" / jab.JAB_CLIENT_DLL
            dll.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(home / "bin" / jab.JAB_CLIENT_DLL, dll)
            self._jab_client = jab.JabClient.start(dll)
        except (DriverError, OSError) as exc:
            self._notices.append(
                {
                    "name": "java_access_bridge",
                    "applied": False,
                    "reason": "client_failed",
                    "error": str(exc)[:300],
                }
            )
            return False
        self._java_env = {jab.JAVA_TOOL_OPTIONS: jab.JAB_TOOL_OPTION}
        self._notices.append(
            {
                "name": "java_access_bridge",
                "applied": True,
                "reason": "awt_window_without_uia",
                "java_home_version": jab.java_version(home),
            }
        )
        self._restart_for_accessibility()
        # Yeni JVM köprüye birkaç yüz ms sonra bağlanır; beklenmezse ilk ekran boşuna kör okunur.
        deadline = self.clock.now() + JAB_CONNECT_TIMEOUT_S
        while self.clock.now() < deadline:
            if any(self._jab_client.is_java_window(window.hwnd) for window in proc.windows()):
                break
            self.clock.sleep(0.25)
        return True

    def _java_elements(self, hwnd: int) -> tuple[UIElement, ...]:
        """Swing penceresinin JAB'den okunan öğeleri; köprü kapalıysa ya da etkileşimli öğe yoksa boş."""
        client = self._jab_client
        if client is None or not client.is_java_window(hwnd):
            return ()
        nodes = client.read_window(
            hwnd,
            max_depth=self.cfg.ui.max_depth,
            max_elements=self.cfg.ui.max_elements,
            timeout_s=self.cfg.ui.read_timeout_ms / 1000,
        )
        elements = jab.to_elements(nodes)
        if not tree.has_actionable(elements):
            return ()
        if not self._jab_tree_reported:
            self._jab_tree_reported = True
            self._notices.append({"name": "jab_tree", "elements": len(elements)})
        return elements

    def _flutter_tree_pending(self, hwnd: int, raw: RawTree, elements: tuple[UIElement, ...]) -> bool:
        """(ADR 0068) Yeni açılan Flutter penceresinin ağacı henüz kurulmadı mı?"""
        if not tree.has_flutter_view(raw.root):
            return False
        self._flutter_seen = True
        if tree.has_actionable(elements):
            return False
        now = self.clock.now()
        return now - self._flutter_since.setdefault(hwnd, now) < FLUTTER_TREE_TIMEOUT_S

    def _maybe_enable_chromium_accessibility(self, raw: RawTree, elements: Sequence[UIElement]) -> bool:
        if self._chromium_a11y_decided or self.cfg.chromium_accessibility != "auto":
            return False
        if not _has_chromium_webview(raw, elements):
            return False  # yerel pencere (giriş, ayar diyaloğu): karar web içeriği görülünce verilir
        self._chromium_a11y_decided = True
        actionable = _actionable_count(elements)
        if actionable >= CHROMIUM_AUTO_MIN_ACTIONABLE:
            return False
        proc = self._require_proc()
        plan: LaunchPlan | None = self.plan if self.plan is not None else getattr(proc, "plan", None)
        if plan is not None and plan.kind == "aumid":
            self._notices.append(
                {
                    "name": "chromium_accessibility",
                    "applied": False,
                    "reason": "aumid",
                }
            )
            return False
        self._enable_chromium_accessibility()
        self._notices.append(
            {
                "name": "chromium_accessibility",
                "applied": True,
                "reason": "empty_web_tree",
                "actionable_before": actionable,
            }
        )
        self._restart_for_accessibility()
        return True

    def _restart_for_accessibility(self) -> None:
        proc = self._require_proc()
        self._closing = True
        try:
            proc.kill()
            self._closed_by_back = 0.0
            self.launch()
        finally:
            self._closing = False
