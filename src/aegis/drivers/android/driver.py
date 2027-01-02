"""`AndroidDriver` — `BaseDriver`'ın Android gerçekleştirmesi (TDD-2 §6.13).

İnce bir cephedir: işi adb/ui/input/system_dialogs/device_state/install/logcat/exit_info/telemetry
modülleri yapar. Yetenekler DÜRÜST bildirilir: henüz gerçekleştirilmemiş olanlar (ağ A13, depolama
okuma) beyan edilmez; motor ilgili oracle'ları kapatır. `EXIT_REASON` yalnızca API 30+ cihazlarda,
`RESET_SNAPSHOT` yalnızca emülatörde ve kurulum sonrası snapshot alınabildiyse vardır (A6).

Durum sıfırlama (TDD-2 §6.12, A6): CLEAR_DATA `pm clear` sonrası kurulumda okunan verilmiş çalışma
zamanı izinlerini `pm grant` ile geri verir; SNAPSHOT `aegis_<pkg>_<port>_<apkhash8>` adlı, kurulum +
cihaz hazırlığı sonrası alınmış emülatör snapshot'ına döner (aynı APK için koşular arasında yeniden
kullanılır; paketin eski snapshot'ları silinir).

Zaman: logcat satırları cihaz epoch'uyla gelir. Kurulumda ölçülen saat farkıyla (`clock_offset_ms`,
3 örneğin medyanı) host saatine (`Clock`) çevrilir; korelasyon penceresi bu zamanı kullanır.
"""

from __future__ import annotations

import contextlib
import io
import random
import re
import time
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from aegis.core.canary import StorageScan
from aegis.core.clock import Clock
from aegis.core.config import RunConfig
from aegis.core.errors import DeviceUnavailable, DriverError, InstallFailed
from aegis.core.models import (
    Action,
    ActionResult,
    ActionType,
    AppInfo,
    AppLogLine,
    Capability,
    DeviceEvent,
    DeviceEventType,
    DeviceInfo,
    NetworkMode,
    NetworkSpec,
    Platform,
    PreflightCheck,
    PreflightReport,
    ResetLevel,
    ScreenState,
    TargetSpec,
    TelemetrySnapshot,
)
from aegis.drivers.android import file_picker, sample_files
from aegis.drivers.android.adb import AdbClient, classify_error
from aegis.drivers.android.app_state import (
    apk_hash8,
    declared_screens,
    parse_app_uid,
    parse_granted_runtime_permissions,
    snapshot_name,
    stale_snapshots,
)
from aegis.drivers.android.device_info import read_device_info
from aegis.drivers.android.device_state import DeviceStateGuard, prepare_device, route_to_proxy
from aegis.drivers.android.diagnostics import collect, diagnose
from aegis.drivers.android.emulator import (
    snapshot_delete,
    snapshot_list,
    snapshot_load,
    snapshot_save,
    wait_boot,
)
from aegis.drivers.android.exit_info import enrich_process_death
from aegis.drivers.android.exit_info import fetch as fetch_exit_info
from aegis.drivers.android.frames import FrameCounter
from aegis.drivers.android.holders import HolderProbe
from aegis.drivers.android.input import AppTarget, InputPerformer
from aegis.drivers.android.install import (
    ApkMeta,
    apk_paths,
    check_compat,
    install,
    missing_features,
    read_apk_meta,
    runs_translated,
    select_splits,
    uninstall,
    verify_installed,
)
from aegis.drivers.android.logcat import HOLD_S, EventAssembler, LogcatHub, parse_line
from aegis.drivers.android.saves import SaveWatch
from aegis.drivers.android.storage import AppStorage
from aegis.drivers.android.system_ca import SystemCa
from aegis.drivers.android.system_dialogs import (
    DialogDecision,
    DialogKind,
    DialogState,
    SystemDialog,
    classify,
    decide,
)
from aegis.drivers.android.telemetry import (
    CpuSampler,
    median,
    parse_activity_records,
    parse_epoch_ns,
    parse_meminfo,
    parse_proc_stat,
)
from aegis.drivers.android.ui import UiReader, connect_u2, l1_screen_hash, parse_screen, short_activity
from aegis.drivers.android.wireguard import WireGuardTunnel
from aegis.drivers.base import BaseDriver

MAX_DIALOG_ROUNDS = 3
DIALOG_SETTLE_S = 0.5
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
        Capability.HARDWARE_KEYS,
        Capability.ROTATE,
        Capability.BACKGROUND_FOREGROUND,
        Capability.RAPID_TAP,
        Capability.MEMORY_PRESSURE,
        Capability.RESET_RESTART,
        Capability.RESET_CLEAR_DATA,
        Capability.RESET_REINSTALL,
        Capability.DEEP_LINK,
        Capability.COMPONENT_LAUNCH,
        Capability.CRASH_EVENTS,
        Capability.MEMORY_METRICS,
        Capability.CPU_METRICS,
        Capability.NETWORK_PROXY,
    }
)
EXIT_INFO_MIN_API = 30
NIGHT_MODE_MIN_API = 29  # sistem teması Android 10'da geldi
# `install -g` ile verilmeyen özel izinler (appop) → sorulmaya başlandığı API
SPECIAL_ACCESS = {"SCHEDULE_EXACT_ALARM": 31, "USE_FULL_SCREEN_INTENT": 34, "SYSTEM_ALERT_WINDOW": 23}
CLOCK_SAMPLES = 3
SNAPSHOT_BOOT_S = 60.0
CRASH_FLUSH_POLL_S = 0.25
CRASH_FLUSH_MAX_S = HOLD_S + 0.75  # ölüm sonrası crash bloğu/am_* gelsin diye en fazla bu kadar beklenir


# ARM çevirisi altında uygulamanın değil çeviricinin hatası olabilecek olaylar (Java istisnası değil)
SYSTEM_PROCESS = "system_server"
_TRANSLATION_SUSPECTS = frozenset(
    {DeviceEventType.CRASH_NATIVE, DeviceEventType.ANR, DeviceEventType.PROCESS_DIED}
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
        hub_factory: Callable[[AdbClient], LogcatHub] = LogcatHub,
        wall: Callable[[], float] = time.time,
    ) -> None:
        self.adb = adb
        self.config = config
        self.cfg = config.platform.android
        self.clock = clock
        self.rng = rng
        self.guard_path = guard_path
        self.run_id = run_id
        self.apk_meta = apk_meta
        self._missing_features: list[str] = []  # uygulamanın şart koştuğu, cihazda olmayan donanım
        self._translated = False  # ARM uygulaması x86 emülatörde çeviriyle çalışıyor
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
        self._picker = file_picker.PickerState()
        self._last_screen: ScreenState | None = None
        self._frames = FrameCounter(lambda *argv: self.adb.query(*argv, check=False, timeout_s=10).stdout)
        self._screen_size: tuple[int, int] = (0, 0)  # şu anki yön (dokunma/kaydırma koordinatları)
        self._natural_size: tuple[int, int] = (0, 0)  # doğal yön (UI dökümü bu boyuttan yönlenir)
        self._secure_windows: set[str] = set()
        self._watch: tuple[str, ...] = ()
        self._torn_down = False
        self._root_cache: bool | None = None  # _emulator_root()
        self._ime_tracked = False
        self._hub_factory = hub_factory
        self._wall = wall
        self._hub: LogcatHub | None = None
        self._assembler: EventAssembler | None = None
        self._offset_s = 0.0
        self._cpu = CpuSampler()
        self._cpu_main = CpuSampler()
        self._notices: list[dict[str, Any]] = []
        self._holders: HolderProbe | None = None
        self._system_ca: SystemCa | None = None
        self._tunnel: WireGuardTunnel | None = None
        self._exit_info_warned = False
        self._system_pids: tuple[int, ...] = ()  # system_server; değişirse Android yeniden başlamıştır
        self._granted: list[str] = []  # kurulum sonrası verilmiş çalışma zamanı izinleri
        self._network: NetworkSpec | None = None
        self._snapshot: str | None = None  # RESET_SNAPSHOT için snapshot adı

    # ------------------------------------------------------------ yetenekler / ortam
    def capabilities(self) -> frozenset[Capability]:
        caps = set(BASE_CAPABILITIES)
        if self._api_level() >= EXIT_INFO_MIN_API:
            caps.add(Capability.EXIT_REASON)
        if self._snapshot is not None:
            caps.add(Capability.RESET_SNAPSHOT)
        if self._storage_enabled():
            caps.add(Capability.APP_STORAGE_READ)
        if self.cfg.stress.process_death_restore:
            caps.add(Capability.PROCESS_KILL)
        if self._api_level() >= NIGHT_MODE_MIN_API:
            caps.add(Capability.SETTING_CHANGE)
        return frozenset(caps)

    def _storage_enabled(self) -> bool:
        """`run-as` yalnızca debuggable APK'da çalışır (TDD-2 §6.13); `storage.scan` ile kapatılabilir."""
        scan = self.config.platform.android.storage.scan
        debuggable = bool(self.apk_meta.debuggable) if self.apk_meta is not None else False
        if self._app is not None and self._app.debuggable is not None:
            debuggable = self._app.debuggable
        return debuggable if scan == "auto" else bool(scan) and debuggable

    def _api_level(self) -> int:
        try:
            return self.device_info().api_level or 0
        except DriverError:
            return 0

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
                self._translated = runs_translated(self.apk_meta, info.abi)
                if self._translated:
                    self._notices.append(
                        {"name": "translated_abi", "built_for": list(self.apk_meta.abis), "device": info.abi}
                    )
                if self.apk_meta.required_features:
                    listing = self.adb.query("pm", "list", "features", check=False).stdout
                    self._missing_features = missing_features(self.apk_meta.required_features, listing)
                if self._missing_features:
                    self._notices.append({"name": "missing_features", "features": self._missing_features})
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
            info = read_device_info(self.adb)
            self._offset_s = self._measure_clock_offset()
            self._device = info.model_copy(update={"clock_offset_ms": round(self._offset_s * 1000, 1)})
            self._natural_size = (self._device.screen_width, self._device.screen_height)
            self._screen_size = self._natural_size
        return self._device

    def _measure_clock_offset(self) -> float:
        """cihaz_saati − host_saati (sn): `date +%s%N` gidiş-dönüşünün ortasına göre, 3 örnek medyanı."""
        samples: list[float] = []
        for _ in range(CLOCK_SAMPLES):
            before = self._wall()
            out = self.adb.query("date", "+%s%N", check=False, timeout_s=10).stdout
            after = self._wall()
            device = parse_epoch_ns(out)
            if device is not None:
                samples.append(device - (before + after) / 2)
        return median(samples) if samples else 0.0

    def _device_now(self) -> float:
        return self._wall() + self._offset_s

    def _to_host(self, device_ts: float) -> float:
        """Cihaz epoch'u → host `Clock` zamanı (olay sırası ve korelasyon için)."""
        return self.clock.now() - max(0.0, self._device_now() - device_ts)

    # ------------------------------------------------------------ kurulum
    def _apks(self, artifact: Path) -> list[Path]:
        apks = apk_paths(artifact)
        return apks if len(apks) == 1 else select_splits(apks, self.device_info())

    def setup(self, target: TargetSpec, network: NetworkSpec | None) -> AppInfo:
        self._target = target
        if network is not None and self._system_ca_wanted():
            SystemCa.check_root(self.adb)  # cihazda bir şey değişmeden önce
        wireguard = network is not None and network.mode is NetworkMode.WIREGUARD
        if wireguard:
            WireGuardTunnel.check(self.adb, self.device_info().is_emulator)
        meta = self.apk_meta or read_apk_meta(target.artifact_path)
        self.apk_meta = meta
        paths = [*self._apks(target.artifact_path), *target.extra_artifacts]
        install(
            self.adb,
            paths,
            grant=self.cfg.grant_runtime_permissions,
            package=meta.package,
            allow_uninstall_existing=self.cfg.allow_uninstall_existing,
        )
        if not verify_installed(self.adb, meta.package, meta.version_code):
            raise InstallFailed(f"{meta.package} kuruldu ama doğrulanamadı (pm path / versionCode)")
        if self.cfg.grant_runtime_permissions:
            self._grant_special_access(meta.package)
        self.guard = DeviceStateGuard.create(
            self.adb,
            self.guard_path,
            self.run_id,
            self.adb.serial or "",
            datetime.now(UTC).isoformat(timespec="seconds"),
        )
        prepare_device(self.guard, self.cfg)
        if self.device_info().is_emulator:  # kullanıcının telefonuna dosya konmaz
            error = sample_files.push(self.adb, self.guard)
            if error is not None:
                self._notices.append({"name": "sample_files_failed", "error": error[:300]})
        self._network = network
        if network is not None and not wireguard:
            route_to_proxy(self.guard, network)  # uygulama başlamadan önce: ilk istekler de görülsün
        if network is not None and self._system_ca_wanted():
            self._start_system_ca(network, meta.package)  # uygulama başlamadan önce
        self._connect()
        if wireguard:
            self._tunnel = WireGuardTunnel(
                self.adb, self.guard, self.clock, self._connect, self._package_uid, meta.package
            )
            self._tunnel.start()
        info = self.device_info()
        self._build_ui()
        self._assembler = EventAssembler(meta.package, to_host=self._to_host)
        self._assembler.watch(self._watch)
        self._force_stop(meta.package)
        package_dump = self.adb.query("dumpsys", "package", meta.package, check=False, timeout_s=20).stdout
        self._granted = parse_granted_runtime_permissions(package_dump)
        self._assembler.uid = parse_app_uid(package_dump)
        if info.is_emulator and self.cfg.use_snapshot:
            self._prepare_snapshot(meta.package, paths)
        self._cpu = CpuSampler(self._cores())
        self._cpu_main = CpuSampler()
        self._hub = self._hub_factory(self.adb)
        self._hub.watch = self._watch
        self._hub.start(clear=True)
        self._system_pids = self._pidofs(SYSTEM_PROCESS)
        self._app = AppInfo(
            app_id=meta.package,
            version_name=meta.version_name,
            version_code=meta.version_code,
            launcher_entry=meta.launcher,
            declared_screens=declared_screens(
                meta.activities, meta.package, meta.launcher, self.config.static.ignore_packages
            ),
            debuggable=meta.debuggable,
            network_access=meta.internet,
        )
        return self._app

    # ------------------------------------------------------------ sistem CA'sı (ADR 0031)
    def _system_ca_wanted(self) -> bool:
        return self.config.network.ca_strategy == "system_store_root"

    def _start_system_ca(self, network: NetworkSpec, package: str) -> None:
        if self._system_ca is None:
            if network.ca_cert_path is None:
                raise DriverError("proxy CA sertifikası bulunamadı")
            assert self.guard is not None
            self._system_ca = SystemCa(self.adb, self.guard, network.ca_cert_path)
        self._system_ca.start(self._package_uid(package))

    def _package_uid(self, package: str) -> int:
        out = self.adb.query("pm", "list", "packages", "-U", package).stdout
        match = re.search(rf"^package:{re.escape(package)} uid:(\d+)", out, re.MULTILINE)
        if match is None:
            raise DriverError(f"{package}: uid bulunamadı")
        return int(match[1])

    def _restart_tunnel(self) -> None:
        """Yeniden kurulumda uid değişir; açık tünel eski uid'yi kapsamayı sürdürür."""
        if self._tunnel is None or self._network is None:
            return
        try:
            self._tunnel.start()
        except DriverError as exc:
            self._notices.append({"name": "tunnel_failed", "error": str(exc)[:300]})

    def _restart_system_ca(self) -> None:
        """Yeniden kurulumda uid değişir; bağlantı kopunca izleyici ölür."""
        if self._system_ca is None or self._network is None or self._app is None:
            return
        try:
            self._start_system_ca(self._network, self._app.app_id)
        except DriverError as exc:
            self._notices.append({"name": "ca_injection_failed", "error": str(exc)[:300]})

    def _build_ui(self) -> None:
        """uiautomator2 bağlantısı üzerinde okuyucu ve girdi katmanını (yeniden) kurar."""
        assert self.apk_meta is not None
        package = self.apk_meta.package
        device = self._connect()
        if self.reader is not None:
            self.reader.close()
        self.reader = UiReader(
            device, self.adb, self.cfg.ui.dump_timeout_s, self.cfg.ui.fallback_uiautomator_cli
        )
        self.performer = InputPerformer(
            device,
            self.adb,
            self.clock,
            self.cfg.input,
            AppTarget(self.apk_meta.package, self.apk_meta.launcher),
            self._screen_size,
            guard=self.guard,
            on_ime_needed=self._track_ime,
            on_reset=lambda action: self.reset_app_state(ResetLevel(action.params.get("level", "restart"))),
            current_app=self.reader.current_app,
            on_tool_kill=lambda: self._mark_tool_kill(package),
            before_kill=self._before_kill,
            save_watch=lambda: self._save_watch(package),
        )

    def _save_watch(self, package: str) -> SaveWatch | None:
        """Dosyaları okuyamıyorsak (debuggable değil, root yok) kayıt dosyası denetlenmez."""
        if not (self.cfg.stress.process_death_restore and self.cfg.stress.check_saves):
            return None
        if self._app is not None and self._app.debuggable:
            return SaveWatch.as_app(self.adb, package, self.clock.sleep)
        return SaveWatch.as_root(self.adb, package, self.clock.sleep) if self._emulator_root() else None

    def _prepare_snapshot(self, package: str, paths: Sequence[Path]) -> None:
        """Kurulum + hazırlık sonrası temiz durum snapshot'ı (varsa yeniden kullanılır)."""
        port = self._network.proxy_port if self._network is not None else 0
        name = snapshot_name(package, port, apk_hash8(paths))
        try:
            existing = snapshot_list(self.adb)
            for old in stale_snapshots(existing, package, keep=name):
                snapshot_delete(self.adb, old)
            if name not in existing:
                snapshot_save(self.adb, name)
            self._snapshot = name
            self._notices.append({"name": "snapshot_ready", "snapshot": name, "reused": name in existing})
        except DriverError as exc:
            self._notices.append({"name": "snapshot_unavailable", "error": str(exc)[:300]})

    def _cores(self) -> int:
        out = self.adb.shell("nproc", check=False, timeout_s=10).stdout.strip()
        return int(out) if out.isdigit() and int(out) > 0 else 1

    def _pidofs(self, package: str) -> tuple[int, ...]:
        return self._pidofs_seen(package) or ()

    def _pidofs_seen(self, package: str) -> tuple[int, ...] | None:
        """Süreçler; None: cihaza ulaşılamadı. O durumda çıktı "süreç yok" ile aynı görünür (boş, rc 1)."""
        out = self.adb.query("pidof", package, check=False, timeout_s=10)
        if out.rc != 0 and isinstance(classify_error(out), DeviceUnavailable):
            return None
        return tuple(int(p) for p in out.stdout.split() if p.isdigit())

    def _note_pids(self, package: str) -> tuple[int, ...]:
        """Canlı süreçleri okuyup birleştiriciye bildirir. Kopan cihaz ölüm sayılmaz."""
        pids = self._pidofs_seen(package)
        if pids is not None and self._assembler is not None:
            self._assembler.note_pidof(pids, self._device_now())
        return pids or ()

    def _force_stop(self, package: str, check: bool = False) -> None:
        """Araç kaynaklı durdurma: PID önceden işaretlenir, ölümü bulgu sayılmaz (STAB-DEATH-001 değil)."""
        self._mark_tool_kill(package)
        self.adb.shell("am", "force-stop", package, check=check)

    def _mark_tool_kill(self, package: str) -> None:
        if self._assembler is not None:
            self._assembler.pids.mark_tool_kill(self._pidofs(package))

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
        self._hold_settings(performer)
        self._record_app_start(performer.launch())
        self._hold_orientation()

    def _hold_settings(self, performer: InputPerformer) -> None:
        """Ayar senaryosu yarıda kaldıysa (ör. koyu temada çökme) uygulama özgün ayarlarla başlar."""
        try:
            performer.restore_settings()
        except DriverError as exc:  # teardown yine dener
            self._notices.append({"name": "settings_not_restored", "error": str(exc)[:300]})

    def _hold_orientation(self) -> None:
        """Uygulama her zaman doğal yönde başlar. Yataydayken çöken uygulama yeniden başlatılınca Android
        `user_rotation`'ı kendisi yataya çeviriyor (API 34'te ölçüldü); koşunun sonucu bir önceki koşunun
        nasıl bittiğine bağlı kalıyordu. Özgün değerler guard'da kayıtlıdır."""
        if self.guard is None:
            return
        rotation = self.guard.get_setting("system", "user_rotation")
        if rotation in {None, "0"}:
            return
        try:
            self._connect().set_orientation("n")
        except Exception as exc:  # yön kurulamaması koşuyu durdurmaz
            self._notices.append({"name": "orientation_not_reset", "error": str(exc)[:300]})
        else:
            self._notices.append({"name": "orientation_reset", "user_rotation": rotation})

    def reset_app_state(self, level: ResetLevel) -> None:
        performer, _, app = self._require()
        package = app.app_id
        if level is ResetLevel.RESTART:
            self._force_stop(package, check=True)
        elif level is ResetLevel.CLEAR_DATA:
            self._mark_tool_kill(package)
            self.adb.shell("pm", "clear", package)
            for permission in self._granted:  # pm clear çalışma zamanı izinlerini de sıfırlar
                self.adb.shell("pm", "grant", package, permission, check=False)
            if self.cfg.grant_runtime_permissions:
                self._grant_special_access(package)
        elif level is ResetLevel.REINSTALL:
            assert self._target is not None
            self._mark_tool_kill(package)
            uninstall(self.adb, package)
            install(
                self.adb,
                self._apks(self._target.artifact_path),
                grant=self.cfg.grant_runtime_permissions,
                package=package,
            )
            if self.cfg.grant_runtime_permissions:
                self._grant_special_access(package)
            self._restart_system_ca()
            self._restart_tunnel()
        elif level is ResetLevel.SNAPSHOT and self._snapshot is not None:
            self._load_snapshot(self._snapshot)
            performer, _, _ = self._require()
        else:
            raise DriverError(f"sıfırlama seviyesi desteklenmiyor: {level.value}")
        self._record_app_start(performer.launch())
        self._hold_orientation()

    def _record_app_start(self, result: dict[str, Any]) -> None:
        achieved = result.get("achieved", {})
        total = achieved.get("total_time_ms")
        if total is not None:
            self._notices.append(
                {"name": "app_start", "total_ms": int(total), "state": achieved.get("launch_state")}
            )

    def _load_snapshot(self, name: str) -> None:
        """Snapshot'a döner: logcat okuyucuları ve uiautomator2 bağlantısı yeniden kurulur. Cihaz
        ayarları snapshot'ta test değerleridir; guard teardown'da yine özgün değerlere döner."""
        assert self._app is not None
        self._mark_tool_kill(self._app.app_id)
        if self._hub is not None:
            self._hub.stop()
        try:
            snapshot_load(self.adb, name)
            wait_boot(self.adb, min(self.cfg.boot_timeout_s, SNAPSHOT_BOOT_S), clock=self.clock, poll_s=1.0)
        except DriverError as exc:
            # Başarısız yükleme misafir sistemi bozabilir (ölçüldü: `settings` servisi kayboldu): bir daha
            # denenmez; merdiven bu basamağı atlar.
            self._snapshot = None
            self._notices.append({"name": "snapshot_unavailable", "error": str(exc)[:300]})
            raise DeviceUnavailable(f"snapshot'a dönülemedi: {exc}") from exc
        self._u2 = None
        self._build_ui()
        self._reconnect_network()
        self._hub = self._hub_factory(self.adb)
        self._hub.watch = self._watch
        self._hub.start(clear=True)

    def reconnect(self) -> bool:
        """uiautomator2 sunucusunu yeniden başlatıp okuyucu/girdi katmanını yeniden kurar (TDD-1 §11.1/7)."""
        if self._u2 is not None:
            with contextlib.suppress(Exception):
                self._u2.stop_uiautomator()
        self._u2 = None
        try:
            self._build_ui()
        except Exception as exc:
            self._notices.append({"name": "reconnect_failed", "error": f"{type(exc).__name__}: {exc}"[:300]})
            return False
        self._reconnect_network()
        return True

    def _reconnect_network(self) -> None:
        if self._network is None or self.guard is None:
            return
        try:
            self.guard.reapply_reverses()
        except DriverError as exc:
            self._notices.append({"name": "proxy_route_failed", "error": str(exc)[:300]})
        if self._system_ca is not None and not self._system_ca.alive:
            self._restart_system_ca()

    def release_network(self) -> None:
        if self._network is None or self.guard is None:
            return
        self._network = None
        errors = self.guard.restore_network()
        if errors:
            raise DriverError("proxy ayarı geri alınamadı: " + "; ".join(e.error for e in errors))

    def teardown(self) -> None:
        """İdempotent: uygulamayı durdurur, uiautomator sunucusunu kapatır, guard'ı geri yükler."""
        if self._torn_down:
            return
        self._torn_down = True
        errors: list[str] = []
        steps: list[tuple[str, Callable[[], object]]] = []
        if (app := self._app) is not None:
            steps.append(("uygulama", lambda: self._force_stop(app.app_id)))
        if self._hub is not None:
            steps.append(("logcat", self._hub.stop))
        if self._system_ca is not None:
            steps.append(("sertifika izleyicisi", self._system_ca.stop_watcher))
        if self.reader is not None:
            steps.append(("ekran okuyucu", self.reader.close))
        if self._u2 is not None:
            steps.append(("uiautomator", self._u2.stop_uiautomator))
        for name, stop in steps:
            try:
                stop()
            except Exception as exc:  # bir adım düşse de cihaz ayarları geri yüklenir
                errors.append(f"{name} durdurulamadı: {exc}")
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
        for turn in range(MAX_DIALOG_ROUNDS + file_picker.MAX_STEPS):
            if turn >= MAX_DIALOG_ROUNDS and screen.foreground_app not in file_picker.PACKAGES:
                break
            if not self._handle_dialog(screen):
                break
            self.clock.sleep(DIALOG_SETTLE_S)
            screen = self._read_screen(reader, app.app_id)
        if screen.foreground_app not in file_picker.PACKAGES:
            self._picker.closed()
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
        parsed = parse_screen(raw.xml, package, self.cfg.ui.allowed_foreign_apps, self._natural_size)
        if parsed.screen_size is not None and parsed.screen_size != self._screen_size:
            self._set_size(parsed.screen_size)  # uygulama/kullanıcı yönü değiştirdi
        window = short_activity(raw.package, raw.activity)
        return ScreenState(
            screen_hash=l1_screen_hash(raw.package, window, parsed.elements),
            abstraction_level=1,
            foreground_app=raw.package,
            window_name=window,
            is_target_app=raw.package == package,
            elements=self.performer.with_input_types(parsed.elements, window)
            if self.performer
            else parsed.elements,
            tree_available=parsed.tree_available,
            secure_window=window in self._secure_windows,
            captured_at=self.clock.now(),
        )

    def _handle_dialog(self, screen: ScreenState) -> bool:
        dialog = classify(screen.elements, screen.foreground_app)
        if dialog is None:
            return False
        if dialog.kind is DialogKind.DOCUMENTS_UI:
            step = file_picker.decide_picker(screen.elements, self._picker, self.device_info().is_emulator)
            decision = DialogDecision(step.choice, step.target)
        elif dialog.kind is DialogKind.BLUETOOTH and not self.device_info().is_emulator:
            decision = DialogDecision("deny", dialog.buttons["button2"])  # kullanıcının telefonunda açılmaz
        else:
            decision = decide(dialog, self.cfg.permission_dialog_policy, self.rng, self._dialogs)
        if dialog.kind is DialogKind.BLUETOOTH and decision.choice == "allow" and self.guard is not None:
            self.guard.record_bluetooth()
        performer, _, _ = self._require()
        if decision.button is not None:
            x, y = decision.button.bounds.center
            try:
                self._connect().click(x, y)
            except Exception:  # pencere açık kalırsa keşif onun arkasında kilitlenir
                self.adb.shell("input", "tap", str(x), str(y))
        elif decision.choice == "scroll":
            width, height = self._screen_size
            middle, start, end = str(width // 2), str(height * 8 // 10), str(height * 3 // 10)
            self.adb.shell("input", "swipe", middle, start, middle, end, "400")
        elif decision.choice != "wait":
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
                    "other_app": self._other_app(dialog),
                },
            )
        )
        return True

    def _other_app(self, dialog: SystemDialog) -> bool:
        """Çökme/ANR diyaloğu başka bir uygulama için mi ("Pixel Launcher isn't responding")? Diyalog
        metni uygulamanın adıyla başlar; hedefin adı bilinmiyorsa ya da metinde geçiyorsa hedefe ait sayılır
        (A17)."""
        if dialog.kind not in (DialogKind.APP_ANR, DialogKind.APP_CRASH):
            return False
        label = self.apk_meta.label if self.apk_meta is not None else None
        if not label or not dialog.message:
            return False
        return label.casefold() not in dialog.message.casefold()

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
        """Canlılık + PID + ön plan; süreç yaşıyorsa PSS/heap/Activity sayısı ve CPU (TDD-2 §6.9)."""
        _, reader, app = self._require()
        pids = self._note_pids(app.app_id)
        pid: int | None = pids[0] if pids else None
        if self._assembler is not None:
            pid = self._assembler.pids.current
        foreground = reader.current_app()[0] == app.app_id
        metrics: dict[str, float] = {}
        memory_kb: int | None = None
        cpu_percent: float | None = None
        if pid is not None:
            gc_forced = self._force_gc(app, pid)
            mem = parse_meminfo(
                self.adb.shell("dumpsys", "meminfo", app.app_id, check=False, timeout_s=20).stdout
            )
            if mem is not None:
                memory_kb = mem.total_pss_kb
                metrics.update(mem.metrics())
                if gc_forced:
                    metrics["gc_forced"] = 1.0
                    records = parse_activity_records(
                        self.adb.query("dumpsys", "activity", "activities", check=False, timeout_s=20).stdout,
                        app.app_id,
                    )
                    if records is not None:
                        metrics["activity_records"] = float(records)
                        self._ask_holders(app, pid, metrics, foreground)
            cpu_percent = self._sample_cpu(pid, metrics)
            if foreground and self._last_screen is not None and not self._last_screen.tree_available:
                frames = self._frames.sample(app.app_id)
                if frames is not None:
                    metrics["surface_new_frames"] = float(frames.new_frames)
                    metrics["surface_fps"] = frames.per_second
            if self._auto(self.cfg.telemetry.fd_metrics, app):
                fds = self.adb.shell("run-as", app.app_id, "ls", f"/proc/{pid}/fd", check=False, timeout_s=10)
                if fds.rc == 0:
                    metrics["open_fds"] = float(len(fds.stdout.split()))
        return TelemetrySnapshot(
            timestamp=self.clock.now(),
            process_alive=pid is not None,
            pid=pid,
            in_foreground=foreground,
            cpu_percent=cpu_percent,
            memory_kb=memory_kb,
            metrics=metrics,
        )

    @staticmethod
    def _auto(setting: bool | str, app: AppInfo) -> bool:
        """`auto` → debuggable ise açık; `true` da run-as gerektirdiği için debuggable olmadan çalışmaz."""
        return bool(app.debuggable) and (setting == "auto" or setting is True)

    def _ask_holders(self, app: AppInfo, pid: int, metrics: dict[str, float], foreground: bool) -> None:
        """Yığında olmayan Activity kalıcı görünüyorsa onu tutanı bellek dökümünden bulur (ADR 0061)."""
        if not self.cfg.telemetry.activity_holders:
            return
        if self._holders is None or self._holders.package != app.app_id:
            self._holders = HolderProbe(self.adb, app.app_id, self.clock.sleep, self.clock.now)
        excess = int(metrics.get("activities", 0) - metrics["activity_records"])
        notice = self._holders.sample(pid, excess, foreground)
        if notice is not None:
            self._notices.append(notice)

    def _before_kill(self, pids: tuple[int, ...]) -> None:
        notice = self._holders.before_kill(pids) if self._holders is not None else None
        if notice is not None:
            self._notices.append(notice)

    def _force_gc(self, app: AppInfo, pid: int) -> bool:
        """ART'ta SIGUSR1 GC tetikler (ADR 0023). Debuggable uygulamada `run-as`; değilse root'lu
        emülatörde `su 0` (ADR 0038). Gerçek cihazda `su` denenmez: root yöneticisi ekrana izin
        penceresi açar ve koşuyu bozar."""
        setting = self.cfg.telemetry.gc_before_meminfo
        if setting is False:
            return False
        if app.debuggable:
            prefix: tuple[str, ...] = ("run-as", app.app_id)
        elif self._emulator_root():
            prefix = ("su", "0")
        else:
            return False
        out = self.adb.shell(*prefix, "kill", "-10", str(pid), check=False, timeout_s=10)
        if out.rc != 0:
            return False
        if self.cfg.telemetry.gc_settle_ms:
            self.clock.sleep(self.cfg.telemetry.gc_settle_ms / 1000)
        return True

    def _grant_special_access(self, package: str) -> None:
        """`install -g` yalnızca çalışma zamanı izinlerini verir. "Tüm dosyalara erişim" (API 30+) bir
        appop'tur: isteyen uygulama (ör. not/dosya uygulamaları) ilk açılışta Ayarlar'a yönlendirir ve
        keşif o ekranda takılır (A17). İzni beyan etmeyen uygulamada etkisizdir; kaldırınca silinir.

        `SPECIAL_ACCESS` izinleri yalnız manifestinde isteyen uygulamaya verilir (ADR 0071)."""
        api = self.device_info().api_level
        if api is not None and api >= 30:
            self.adb.shell(
                "appops", "set", package, "MANAGE_EXTERNAL_STORAGE", "allow", check=False, timeout_s=10
            )
        wanted = self.apk_meta.permissions if self.apk_meta is not None else ()
        for op, since in SPECIAL_ACCESS.items():
            if api is not None and api >= since and f"android.permission.{op}" in wanted:
                self.adb.shell("appops", "set", package, op, "allow", check=False, timeout_s=10)

    def _emulator_root(self) -> bool:
        """Emülatörde `su 0` çalışıyor mu (bir kez sorulur)."""
        if self._root_cache is None:
            ok = False
            if self.device_info().is_emulator:
                out = self.adb.shell("su", "0", "id", "-u", check=False, timeout_s=10)
                ok = out.rc == 0 and out.stdout.strip() == "0"
            self._root_cache = ok
        return self._root_cache

    def _sample_cpu(self, pid: int, metrics: dict[str, float]) -> float | None:
        out = self.adb.shell(
            "cat", f"/proc/{pid}/stat", f"/proc/{pid}/task/{pid}/stat", check=False, timeout_s=10
        )
        lines = out.stdout.strip().splitlines()
        now = self._wall()
        proc = parse_proc_stat(lines[0]) if lines else None
        main = parse_proc_stat(lines[1]) if len(lines) > 1 else None
        if proc is None:
            return None
        metrics["threads"] = float(proc.threads)
        core = self._cpu.sample(proc, now)
        if main is not None:
            # Ana thread'in starttime'ı süreçle aynıdır: yeniden başlatmada sampler sıfırlanır.
            main_core = self._cpu_main.sample(main, now)
            if main_core is not None:
                metrics["main_thread_cpu_percent"] = round(main_core, 1)
        if core is not None:
            metrics["cpu_core_percent"] = round(core, 1)
        normalized = self._cpu.normalized(core)
        return None if normalized is None else round(normalized, 1)

    def drain_events(self) -> list[DeviceEvent]:
        """Diyalog olayları + logcat olayları (tekilleştirilmiş, hedef pakete süzülmüş).

        Süreç öldüyse ve birleştiricide bekleyen blok/aday varsa crash bloğunun tamamlanması için en
        fazla `CRASH_FLUSH_MAX_S` beklenir: bir çökme tek olay olur ve sonraki başlatmaya karışmaz.
        """
        events, self._events = self._events, []
        assembler = self._assembler
        if assembler is None or self._hub is None or self._app is None:
            return events
        pids = self._pidofs_seen(self._app.app_id)
        self._feed()
        if pids is not None:  # kopan cihaz ölüm sayılmaz
            assembler.note_pidof(pids, self._device_now())
        pid = assembler.pids.current
        logged = assembler.poll(self._device_now())
        deadline = self.clock.now() + CRASH_FLUSH_MAX_S
        # Çökmeden sonra sistem uygulamayı hemen yeniden başlatabilir (pid yine dolu): bekleyen bir
        # çökme bloğu/am_crash varsa süreç canlı olsa da tamamlanması beklenir.
        while (
            assembler.crash_pending() or (pid is None and assembler.pending())
        ) and self.clock.now() < deadline:
            self.clock.sleep(CRASH_FLUSH_POLL_S)
            self._feed()
            logged += assembler.poll(self._device_now())
        events += self._enrich(logged)
        return sorted(events, key=lambda e: e.timestamp)

    def drain_log_lines(self) -> list[AppLogLine]:
        """(A9) Hedef paketin süreçlerine ait main/system satırları, host saatine çevrilmiş."""
        if self._hub is None or self._assembler is None:
            return []
        self._feed()  # yeni süreç başlangıçları (am_proc_start) önce: PID kümesi güncel olsun
        known = self._assembler.pids.known
        out: list[AppLogLine] = []
        for raw in self._hub.drain_context():
            line = parse_line(raw)
            if line is None or line.pid not in known:
                continue
            out.append(
                AppLogLine(
                    timestamp=self._to_host(line.ts),
                    text=f"{line.level}/{line.tag}({line.pid}): {line.msg}"[:4000],
                )
            )
        return out

    def _feed(self) -> None:
        if self._hub is None or self._assembler is None:
            return
        for stream, line in self._hub.drain_lines():
            self._assembler.feed(stream, line)

    def _enrich(self, events: list[DeviceEvent]) -> list[DeviceEvent]:
        """Çıkış sebebi eklenir; ARM çevirisiyle çalışan uygulamanın çökmesi, ANR'si ve ölümü işaretlenir;
        çökmelere cihazda olmayan zorunlu donanım yazılır."""
        events = self._without_system_restart(self._with_exit_info(events))
        if self._missing_features:
            events = [
                e.model_copy(update={"metadata": {**e.metadata, "missing_features": self._missing_features}})
                if e.type in (DeviceEventType.CRASH_MANAGED, DeviceEventType.CRASH_NATIVE)
                else e
                for e in events
            ]
        if not self._translated:
            return events
        return [
            e.model_copy(update={"metadata": {**e.metadata, "translated": True}})
            if e.type in _TRANSLATION_SUSPECTS
            else e
            for e in events
        ]

    def _with_exit_info(self, events: list[DeviceEvent]) -> list[DeviceEvent]:
        """Ölüm olaylarını exit-info sebebiyle zenginleştirir (API 30+); beklenen sebepler düşer."""
        deaths = [e for e in events if e.type in (DeviceEventType.PROCESS_DIED, DeviceEventType.OOM_KILL)]
        if not deaths or self._app is None:
            return events
        records = (
            fetch_exit_info(self.adb, self._app.app_id) if self._api_level() >= EXIT_INFO_MIN_API else None
        )
        if records is None:
            if not self._exit_info_warned:
                self._exit_info_warned = True
                self._notices.append({"name": "exit_info_unavailable", "api_level": self._api_level()})
            return events
        enriched: list[DeviceEvent] = []
        for event in events:
            if event in deaths:
                updated = enrich_process_death(event, records)
                if updated is not None:
                    enriched.append(updated)
            else:
                enriched.append(event)
        return enriched

    def _without_system_restart(self, events: list[DeviceEvent]) -> list[DeviceEvent]:
        """Android'in kendisi yeniden başladıysa bütün uygulamalar kapanır: nedeni bilinmeyen ölüm uygulamanın
        değildir (geniş tur 52019580116: ölümden sonra önde Ayarlar'ın `FallbackHome` ekranı vardı)."""
        unexplained = [
            e for e in events if e.type is DeviceEventType.PROCESS_DIED and not e.metadata.get("exit_reason")
        ]
        if not unexplained or not self._system_pids:
            return events
        now = self._pidofs_seen(SYSTEM_PROCESS)
        if now is None or now == self._system_pids:
            return events
        self._system_pids = now or self._system_pids  # henüz açılmadıysa sonraki ölümde yine bakılır
        self._notices.append({"name": "system_restarted", "deaths": [e.pid for e in unexplained]})
        return [e for e in events if e not in unexplained]

    def drain_notices(self) -> list[dict[str, Any]]:
        if self._system_ca is not None:
            self._notices += self._system_ca.notices()
        notices, self._notices = self._notices, []
        if self._hub is not None:
            notices += self._hub.drain_notices()
        return notices

    def scan_storage(self, values: tuple[str, ...]) -> StorageScan:
        """(A7) `run-as` ile uygulama depolamasında izlenen değerleri arar (TDD-2 §6.11)."""
        if not self._storage_enabled() or self._app is None:
            return StorageScan(supported=False)
        cfg = self.config.platform.android.storage
        storage = AppStorage(self.adb, self._app.app_id, cfg.max_file_kb, cfg.max_db_kb)
        try:
            return storage.scan(values)
        except DriverError as exc:
            return StorageScan(supported=True, error=f"{type(exc).__name__}: {exc}"[:300])

    def watch_strings(self, values: tuple[str, ...]) -> None:
        self._watch = values
        if self._assembler is not None:
            self._assembler.watch(values)
        if self._hub is not None:
            self._hub.watch = values

    # ------------------------------------------------------------ eylem
    def perform(self, action: Action) -> ActionResult:
        performer, _, _ = self._require()
        screen = self._last_screen or self.get_screen()
        result = performer.perform(action, screen)
        if result.ok and (action.type is ActionType.ROTATE or "rotate_after_ms" in action.params):
            self._refresh_size()
        return result

    def _refresh_size(self) -> None:
        try:
            width, height = self._connect().window_size()
        except Exception:
            return
        self._set_size((int(width), int(height)))

    def _set_size(self, size: tuple[int, int]) -> None:
        self._screen_size = size
        if self.performer is not None:
            self.performer.screen_size = size


def _is_black(path: Path) -> bool:
    try:
        from PIL import Image, ImageStat

        with Image.open(io.BytesIO(path.read_bytes())) as image:
            stat = ImageStat.Stat(image.convert("L").resize((64, 64)))
        return stat.var[0] < 1.0 and stat.mean[0] < 8
    except Exception:
        return False
