"""iOS simülatör sürücüsü — ADR 0052. macOS + Xcode gerekir; gerçek aygıt desteklenmez.

Koşu için ayrı bir simülatör oluşturulur, sonunda silinir; kullanıcının simülatörlerine dokunulmaz
(`platform.ios.simulator` ile açıkça seçilmedikçe). Ekran ve dokunma WebDriverAgent'tan, geri kalanı
`simctl`'den geçer. Uygulama Mac'te sıradan bir süreçtir: canlılığı, belleği ve işlemcisi doğrudan okunur.
"""

from __future__ import annotations

import base64
import contextlib
import json
import os
import platform as host_platform
import plistlib
import re
import shutil
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from aegis.core.canary import StorageScan
from aegis.core.clock import Clock
from aegis.core.config import RunConfig
from aegis.core.errors import AegisError, AppNotRunning, DriverError, DriverTimeout
from aegis.core.models import (
    Action,
    ActionResult,
    AppInfo,
    AppLogLine,
    Bounds,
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
from aegis.drivers.base import BaseDriver
from aegis.drivers.ios import crash, storage, tree
from aegis.drivers.ios.app import SimulatorApp, find_wda, read_app, wda_hint
from aegis.drivers.ios.input import InputPerformer
from aegis.drivers.ios.logs import LogLine, LogStream, ProcessExit, parse_exit
from aegis.drivers.ios.simctl import DEVICE_PREFIX, Simctl, is_macos, process_alive
from aegis.drivers.ios.wda import SPRINGBOARD, WdaClient, WdaError, free_port

REPORTS = Path.home() / "Library" / "Logs" / "DiagnosticReports"
# Simülatördeki süreç bu klasörlere yazamaz; simctl hata da vermez, çıktı sessizce kaybolur (ölçüldü).
UNWRITABLE = ("/private/tmp/", "/private/var/", "/tmp/", "/var/")
OUTPUT_FALLBACK = Path.home() / ".aegis" / "ios-cikti"  # koşu sonunda silinir
SIMULATOR_RECORD = "ios_simulator.json"  # koşu dizininde: yarıda kalan koşunun simülatörü bununla bulunur
WDA_LOG_ENV = "AEGIS_IOS_WDA_LOG"  # tanı için klasör; günlük yazılan metni içerebilir, varsayılan kapalı
POLL_S = 0.5
SLOW_TREE_S = 4.0  # bundan uzun süren okuma donma şüphesidir
STALE_WAIT_S = 10.0  # WebDriverAgent kapanan sürece bir süre daha bakabilir
SAMPLE_TIMEOUT_S = 60.0  # ölçülen en uzun 17 sn
MAX_ALERT_ROUNDS = 3
ALERT_SETTLE_S = 0.7
LAUNCH_WAIT_S = 20.0
OUTPUT_TAIL = 256 * 1024
LOG_LINE_MAX = 64 * 1024
LOG_LINES_KEPT = 500
OUTSIDE_SIGNALS = frozenset({"SIGKILL", "SIGTERM"})  # dışarıdan kapatma: çökme raporu yazılmaz
_PS = re.compile(r"^\s*(?P<rss>\d+)\s+(?:(?P<h>\d+):)?(?P<m>\d+):(?P<s>[\d.]+)\s*$")

CAPABILITIES = frozenset(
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
        Capability.ROTATE,
        Capability.BACKGROUND_FOREGROUND,
        Capability.RAPID_TAP,
        Capability.RESET_RESTART,
        Capability.RESET_CLEAR_DATA,
        Capability.RESET_REINSTALL,
        Capability.DEEP_LINK,
        Capability.CRASH_EVENTS,
        Capability.MEMORY_METRICS,
        Capability.CPU_METRICS,
    }
)


class IosDriver(BaseDriver):
    platform = Platform.IOS

    def __init__(
        self,
        config: RunConfig,
        clock: Clock,
        run_root: Path,
        run_id: str,
        simctl: Simctl | None = None,
        alive: Callable[[int], bool] = process_alive,
        reports: Path = REPORTS,
        log_factory: Callable[[str, str, str], LogStream] = LogStream,
    ) -> None:
        self.cfg = config.platform.ios
        self.clock = clock
        self.run_root = run_root
        self.run_id = run_id
        self.simctl = simctl or Simctl()
        self.wda = WdaClient(0)
        self.back_button: Bounds | None = None
        self.bar_bottom = 0
        self.keyboard = False
        self.max_text_chars = self.cfg.max_text_chars
        self._alive = alive
        self._reports = reports
        self._log_factory = log_factory
        self._log: LogStream | None = None
        self._performer = InputPerformer(self)
        self._app: SimulatorApp | None = None
        self._owned = False  # simülatörü bu koşu mu oluşturdu
        self._device: DeviceInfo | None = None
        self._size = (0, 0)
        self._pid: int | None = None
        self._launched_wall = 0.0
        self._data_dir: Path | None = None  # uygulamanın veri klasörü; yeniden kurulunca değişir
        self._output: Path | None = None  # uygulamanın standart çıktı ve hata klasörü
        self._starts = 0
        self._screen: ScreenState | None = None
        self._hung = False
        self._cpu: tuple[int, float, float] | None = None  # (pid, işlemci sn, ölçüm anı)
        self._events: list[DeviceEvent] = []
        self._notices: list[dict[str, Any]] = []
        self._log_lines: list[AppLogLine] = []
        self._watch: tuple[str, ...] = ()
        self._exits: dict[int, ProcessExit] = {}

    # ------------------------------------------------------------ ortam
    def capabilities(self) -> frozenset[Capability]:
        return CAPABILITIES | ({Capability.APP_STORAGE_READ} if self.cfg.storage_scan else frozenset())

    def preflight(self) -> PreflightReport:
        return PreflightReport(checks=tuple(environment_checks(self.simctl, self.cfg.wda_path)))

    def device_info(self) -> DeviceInfo:
        if self._device is None:
            if self.cfg.simulator:
                found = next((d for d in self.simctl.devices() if d.udid == self.cfg.simulator), None)
                if found is None:
                    raise DriverError(f"simülatör bulunamadı: {self.cfg.simulator}")
                name, runtime, udid = found.name, found.runtime, found.udid
                size = self._size
            else:
                kind = self.simctl.pick_iphone(self.cfg.device_type)
                name, runtime, udid = kind.name, kind.runtime, self.simctl.udid
                size = profile_size(kind.bundle)
            version = runtime.rsplit("iOS-", 1)[-1].replace("-", ".")
            self._device = DeviceInfo(
                platform=Platform.IOS,
                device_id=udid,
                os_version=version,
                model=name,
                abi=host_platform.machine(),
                screen_width=size[0],
                screen_height=size[1],
                is_emulator=True,
            )
            self._size = self._size if any(self._size) else size
        return self._device

    # ------------------------------------------------------------ yaşam döngüsü
    def setup(self, target: TargetSpec, network: NetworkSpec | None) -> AppInfo:
        if network is not None:
            raise DriverError("iOS'ta ağ yakalama desteklenmiyor")
        app = read_app(target.artifact_path)
        runner = find_wda(self.cfg.wda_path)
        if runner is None:
            raise DriverError(f"WebDriverAgent bulunamadı: {wda_hint()}")
        self._start_simulator()
        if self._output is None:
            self._output = output_folder(self.run_root, self.run_id)
            self._output.mkdir(parents=True, exist_ok=True)
        self._app = app
        self._install()
        self.simctl.install(runner.path)
        self._start_wda(runner)
        self._log = self._log_factory(self.simctl.udid, app.path.name, app.bundle_id)
        self._log.start()
        return app.info

    def _start_simulator(self) -> None:
        if self.simctl.udid:
            return
        if self.cfg.simulator:
            self.simctl.udid = self.cfg.simulator
        else:
            kind = self.simctl.pick_iphone(self.cfg.device_type)
            name = f"{DEVICE_PREFIX}{self.run_id}"[:60]
            self.simctl.udid = self.simctl.create(name, kind.identifier, kind.runtime)
            self._owned = True
            record = {"udid": self.simctl.udid, "name": name}
            (self.run_root / SIMULATOR_RECORD).write_text(json.dumps(record), encoding="utf-8")
        self._device = None
        self.simctl.boot(self.cfg.boot_timeout_s)

    def _install(self) -> None:
        app = self._target()
        self._data_dir = None
        self.simctl.install(app.path)
        if self.cfg.grant_permissions:
            out = self.simctl.grant_all(app.bundle_id)
            if out.rc != 0:
                self._notices.append({"name": "permission_grant_failed", "error": out.stderr.strip()[-300:]})

    def _start_wda(self, runner: SimulatorApp) -> None:
        self.wda.port = free_port()
        output: list[str] = []
        if folder := os.environ.get(WDA_LOG_ENV):
            Path(folder).mkdir(parents=True, exist_ok=True)
            name = Path(folder).resolve() / f"wda-{self.wda.port}"
            output = [f"--stdout={name}.out.txt", f"--stderr={name}.err.txt"]
        self.simctl.launch(
            runner.bundle_id,
            "--terminate-running-process",
            *output,
            env={"USE_PORT": str(self.wda.port)},
            timeout_s=self.cfg.wda_timeout_s,
        )
        deadline = time.monotonic() + self.cfg.wda_timeout_s
        while not self.wda.ready():
            if time.monotonic() > deadline:
                raise DriverTimeout(f"WebDriverAgent {self.cfg.wda_timeout_s:.0f} sn içinde açılmadı")
            time.sleep(POLL_S)
        self.wda.open_session()

    def launch(self) -> None:
        app = self._target()
        assert self._output is not None
        self._collect_death()  # önceki sürecin ölümü yeni başlatmaya karışmasın
        self._starts += 1
        self._pid = None
        self._launched_wall = time.time()
        self._pid = self.simctl.launch(
            app.bundle_id,
            "--terminate-running-process",
            f"--stdout={self._stream_path('out')}",
            f"--stderr={self._stream_path('err')}",
        )
        self._hung = False
        self._screen = None
        if not self._stream_path("err").exists():  # istisnanın adı ve yığını bu dosyadan okunur
            self._notices.append({"name": "app_output_missing", "folder": str(self._output)})
        deadline = self.clock.now() + LAUNCH_WAIT_S
        while self._alive(self._pid) and self.clock.now() < deadline:
            if self.wda.active_app() == (app.bundle_id, self._pid):  # aynı adla eski süreç de görünebilir
                return
            self.clock.sleep(POLL_S)

    def _stream_path(self, kind: str) -> Path:
        assert self._output is not None
        return (self._output / f"{self._starts:03d}.{kind}.txt").resolve()

    def reset_app_state(self, level: ResetLevel) -> None:
        app = self._target()
        if level is ResetLevel.SNAPSHOT:
            raise DriverError("sıfırlama seviyesi desteklenmiyor: snapshot")
        self._stop_app()
        if level is not ResetLevel.RESTART:  # veri yalnızca kaldırınca silinir; anahtarlık ayrıca
            self.simctl.uninstall(app.bundle_id)
            self.simctl.reset_keychain()
            self._install()
        self.launch()

    def _stop_app(self) -> None:
        """Araç kaynaklı kapatma: önceki ölüm toplanır, bu kapatma bulgu olmaz."""
        self._collect_death()
        self._pid = None
        self.simctl.terminate(self._target().bundle_id)

    def reconnect(self) -> bool:
        runner = find_wda(self.cfg.wda_path)
        if runner is None or not self.simctl.udid:
            return False
        try:
            self._start_wda(runner)
        except AegisError as exc:
            self._notices.append({"name": "reconnect_failed", "error": str(exc)[:300]})
            return False
        return True

    def teardown(self) -> None:
        log, self._log = self._log, None
        if log is not None:
            log.stop()
        udid, self.simctl.udid = self.simctl.udid, ""
        app, self._app = self._app, None
        self._pid = None
        self._device = None
        output, self._output = self._output, None
        if output is not None and output.is_relative_to(OUTPUT_FALLBACK):
            shutil.rmtree(output, ignore_errors=True)
        if not udid:
            return
        if self._owned:
            self._owned = False
            self.simctl.delete(udid)
            (self.run_root / SIMULATOR_RECORD).unlink(missing_ok=True)
        elif app is not None:
            self.simctl.udid = udid
            try:
                self.simctl.terminate(app.bundle_id)
                self.simctl.uninstall(app.bundle_id)
            finally:
                self.simctl.udid = ""

    def _target(self) -> SimulatorApp:
        if self._app is None:
            raise DriverError("setup() çağrılmadan kullanılamaz")
        return self._app

    # ------------------------------------------------------------ gözlem
    def get_screen(self) -> ScreenState:
        self._target()
        screen = self._read_screen()
        for _ in range(MAX_ALERT_ROUNDS):
            if not self._accept_alert(screen):
                break
            self.clock.sleep(ALERT_SETTLE_S)
            screen = self._read_screen()
        self._screen = screen
        return screen

    def _read_screen(self) -> ScreenState:
        app = self._target()
        active, parsed = self._read_tree()
        if all(parsed.size):
            self._size = parsed.size
        self.back_button = parsed.back
        self.bar_bottom = parsed.bar_bottom
        self.keyboard = parsed.keyboard
        return ScreenState(
            screen_hash=tree.screen_hash(active, parsed.title, parsed.elements),
            abstraction_level=1,
            foreground_app=active,
            window_name=parsed.title,
            is_target_app=active == app.bundle_id,
            elements=parsed.elements,
            tree_available=bool(parsed.elements) or active == SPRINGBOARD,
            captured_at=self.clock.now(),
        )

    def _read_tree(self) -> tuple[str, tree.ParsedTree]:
        """Öndeki uygulama ve ağacı. Uygulama kapanınca ya da yeniden başlayınca WebDriverAgent bir süre eski
        sürece bakar: yeni duruma geçmesi beklenir."""
        app = self._target()
        empty = tree.ParsedTree((), (0, 0))
        deadline = self.clock.now() + STALE_WAIT_S
        while True:
            stale: WdaError | None = None
            active, gone, parsed = "", False, empty
            watch = self._watch_hang()
            try:
                active, active_pid = self.wda.active_app()
                gone = active == app.bundle_id and active_pid is not None and not self._alive(active_pid)
                if not gone:
                    if active == app.bundle_id and self._pid is None and active_pid is not None:
                        self._starts += 1  # uygulamayı sistem başlattı (bağlantı açma): çıktısı yakalanmaz
                        self._launched_wall = time.time()
                        self._pid = active_pid
                    if active != SPRINGBOARD:  # ana ekranın ağacı kullanılmaz, okunması ~4 sn (ADR 0052 §8)
                        with contextlib.suppress(DriverTimeout):  # ağaç okunamadı: boş ekran
                            parsed = tree.parse(self.wda.source(self.cfg.tree_timeout_s), active)
            except WdaError as exc:
                if "is not running" not in str(exc):
                    raise
                stale = exc
            finally:
                hang = watch()
            if not gone and stale is None:
                if active == app.bundle_id and hang is not None:
                    self._report_hang(*hang)
                self._hung = (
                    active != SPRINGBOARD and not parsed.elements and (self._hung or hang is not None)
                )
                return active, parsed
            if self.clock.now() >= deadline:
                if stale is not None and self._pid is not None and self._alive(self._pid):
                    raise stale
                return "", empty  # süreç kapandı, öne henüz başka uygulama gelmedi
            self.clock.sleep(POLL_S)

    def _accept_alert(self, screen: ScreenState) -> bool:
        """Yalnızca sistemin pencereleri (izin, "… içinde aç"); uygulamanın uyarıları keşfe bırakılır."""
        if screen.foreground_app != SPRINGBOARD:
            return False
        try:
            message = str(self.wda.get("/alert/text") or "")
            self.wda.post("/alert/accept")
        except DriverError:
            return False  # açık pencere yok: ana ekran
        self._events.append(
            DeviceEvent(
                type=DeviceEventType.SYSTEM_DIALOG,
                timestamp=self.clock.now(),
                summary=f"permission: allow ({message[:120]})",
                metadata={"dialog": "permission", "choice": "allow", "message": message[:500]},
            )
        )
        return True

    def _watch_hang(self) -> Callable[[], tuple[int, float, list[str]] | None]:
        """Okuma `SLOW_TREE_S`'yi aşarsa ana iş parçacığını okuma sürerken örnekler: donma bitince yanıt da
        gelebilir, sonradan alınan örnek bir şey göstermez. Yığında uygulamanın kodu yoksa (yavaş Mac'te
        bir sistem animasyonu) okuma hâlâ sürerken ikinci bir örnek aynı yeri göstermelidir. Dönen işlev
        okumayı bitirir; ana iş parçacığı meşgulse (süreç, süre, yığın) verir. Her donma bir kez."""
        pid = self._pid
        if self._hung or pid is None:
            return lambda: None
        executable = self._target().executable
        done = threading.Event()
        verdict: list[tuple[str, list[str] | None]] = []

        def busy() -> list[str] | None:
            argv = ["sample", str(pid), "1"]  # `-mayDie` ilk kullanımda 60-100 sn sürüyor
            return crash.main_thread_busy(self.simctl.run(argv, SAMPLE_TIMEOUT_S, None).stdout)

        def sample() -> None:
            try:
                stack = busy()
                if stack is None or crash.runs_app_code(stack, executable):
                    verdict.append(("busy" if stack else "idle", stack))
                    return
                again = None if done.is_set() else busy()
                same = again is not None and again[0] == stack[0]
                verdict.append(("busy", stack) if same else ("system code, once", None))
            except DriverError as exc:
                verdict.append((f"sample: {exc}"[:300], None))

        limit = SLOW_TREE_S
        timer = threading.Timer(limit, sample)
        timer.daemon = True
        started = time.monotonic()
        timer.start()

        def finish() -> tuple[int, float, list[str]] | None:
            took = time.monotonic() - started
            done.set()
            if took < limit:
                timer.cancel()
            timer.join()
            if not verdict:
                return None
            state, stack = verdict[0]
            self._notices.append({"name": "slow_screen", "seconds": round(took, 1), "main_thread": state})
            return None if stack is None else (pid, took, stack)

        return finish

    def _report_hang(self, pid: int, took: float, stack: list[str]) -> None:
        window = self._screen.window_name if self._screen is not None else ""
        self._events.append(
            DeviceEvent(
                type=DeviceEventType.ANR,
                timestamp=self.clock.now() - took,
                pid=pid,
                summary=f"ana iş parçacığı {took:.0f} sn yanıt vermedi",
                raw="\n".join(f"  in {frame}" for frame in stack)[: crash.MAX_RAW],
                metadata={"reason": "main thread busy", "activity": window or None},
            )
        )

    def capture_screenshot(self, dest: Path) -> Path:
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(base64.b64decode(self.wda.screenshot()))
        return dest

    def collect_telemetry(self) -> TelemetrySnapshot:
        app = self._target()
        pid = self._pid if self._pid is not None and self._alive(self._pid) else None
        memory: int | None = None
        cpu: float | None = None
        if pid is not None:
            out = self.simctl.run(["ps", "-o", "rss=,time=", "-p", str(pid)], 10, None)
            match = _PS.match(out.stdout)
            if match is not None:
                memory = int(match["rss"])
                used = int(match["h"] or 0) * 3600 + int(match["m"]) * 60 + float(match["s"])
                cpu = self._cpu_percent(pid, used)
        foreground = pid is not None and self.wda.active_app()[0] == app.bundle_id
        return TelemetrySnapshot(
            timestamp=self.clock.now(),
            process_alive=pid is not None,
            pid=pid,
            in_foreground=foreground,
            cpu_percent=cpu,
            memory_kb=memory,
        )

    def _cpu_percent(self, pid: int, used: float) -> float | None:
        """Bütün çekirdeklere oranla; ilk ölçümde bilinmez."""
        now = time.monotonic()
        before, self._cpu = self._cpu, (pid, used, now)
        if before is None or before[0] != pid or now <= before[2]:
            return None
        cores = os.cpu_count() or 1
        return round(max(0.0, used - before[1]) / (now - before[2]) / cores * 100, 1)

    # ------------------------------------------------------------ olaylar
    def drain_events(self) -> list[DeviceEvent]:
        """Uygulama kapandıysa çökme raporu yazılana kadar sınırlı süre beklenir; çökme bir sonraki
        başlatmaya karışmaz."""
        self._collect_death()
        self._read_log()
        events, self._events = self._events, []
        return sorted(events, key=lambda e: e.timestamp)

    def _collect_death(self) -> None:
        pid = self._pid
        if pid is None or self._alive(pid):
            return
        self._pid = None
        at = self.clock.now()
        self._events.append(self._death_event(pid, at))

    def _death_event(self, pid: int, at: float) -> DeviceEvent:
        app = self._target()
        deadline = self.clock.now() + self.cfg.crash_report_wait_s
        while True:
            errors = self._tail("err")  # simctl çıktıyı süreç kapandıktan sonra da yazabilir
            event = crash.event_from_stderr(errors, app.executable, pid, at)
            if event is not None:
                return event
            report = crash.find_report(self._reports, pid, self._launched_wall)
            if report is not None:
                event = crash.event_from_report(report, app.executable, at)
                fatal = crash.swift_fatal(errors)
                return event if fatal is None else event.model_copy(update={"summary": fatal[:300]})
            self._read_log()
            ended = self._exits.get(pid)
            crashed = ended is None or (ended.domain == "signal" and ended.code not in OUTSIDE_SIGNALS)
            if not crashed or self.clock.now() >= deadline:
                break
            self.clock.sleep(POLL_S)
        if ended is not None and crashed:  # rapor gelmedi ama sinyal biliniyor
            return crash.event_from_signal(ended.code, pid, at)
        reason = f"{ended.domain} {ended.code}" if ended is not None else ""
        return DeviceEvent(
            type=DeviceEventType.PROCESS_DIED,
            timestamp=at,
            pid=pid,
            summary=f"süreç {pid} çökme raporu bırakmadan kapandı ({reason or 'neden bilinmiyor'})",
            metadata={"source": "process", "reason": reason, "exit_reason": reason.replace(" ", "_").upper()},
        )

    def _tail(self, kind: str) -> str:
        try:
            with self._stream_path(kind).open("rb") as handle:
                handle.seek(0, os.SEEK_END)
                handle.seek(max(0, handle.tell() - OUTPUT_TAIL))
                return handle.read().decode("utf-8", errors="replace")
        except OSError:
            return ""

    def watch_strings(self, values: tuple[str, ...]) -> None:
        self._watch = values

    def _read_log(self) -> None:
        if self._log is None:
            return
        if not self._log.alive:
            self._notices.append({"name": "log_stream_restarted", "stream": "app"})
            self._log.start()
        for line in self._log.drain():
            if line.system:
                ended = parse_exit(line.text)
                if ended is not None:
                    self._exits[ended.pid] = ended
                continue
            at = min(self.clock.now(), self.clock.now() - (time.time() - line.wall))
            text = line.text[:LOG_LINE_MAX]
            self._log_lines.append(AppLogLine(timestamp=at, text=f"{line.tag or 'log'}({line.pid}): {text}"))
            self._events += [
                self._log_match(value, line, text, at) for value in self._watch if value in line.text
            ]
        del self._log_lines[:-LOG_LINES_KEPT]

    @staticmethod
    def _log_match(value: str, line: LogLine, text: str, at: float) -> DeviceEvent:
        return DeviceEvent(
            type=DeviceEventType.LOG_MATCH,
            timestamp=at,
            pid=line.pid,
            summary=f"izlenen değer sistem günlüğünde görüldü ({line.tag or 'etiketsiz'})",
            raw=text,
            metadata={"value": value, "tag": line.tag, "own": True},
        )

    def drain_log_lines(self) -> list[AppLogLine]:
        lines, self._log_lines = self._log_lines, []
        return lines

    def drain_notices(self) -> list[dict[str, Any]]:
        notices, self._notices = self._notices, []
        return notices

    def scan_storage(self, values: tuple[str, ...]) -> StorageScan:
        if not self.cfg.storage_scan:
            return StorageScan(supported=False)
        try:
            if self._data_dir is None or not self._data_dir.is_dir():  # sorgu 1-10 sn sürer (ADR 0052 §8)
                self._data_dir = self.simctl.data_dir(self._target().bundle_id)
            return storage.scan(self._data_dir, values, self.cfg.max_file_kb, self.cfg.max_db_kb)
        except (DriverError, OSError) as exc:
            return StorageScan(supported=True, error=f"{type(exc).__name__}: {exc}"[:300])

    # ------------------------------------------------------------ eylem
    def perform(self, action: Action) -> ActionResult:
        self._target()
        return self._performer.perform(action, self._screen or self.get_screen())

    def screen_size(self) -> tuple[int, int]:
        return self._size

    def now(self) -> float:
        return self.clock.now()

    def sleep(self, seconds: float) -> None:
        self.clock.sleep(seconds)

    def foreground(self) -> dict[str, Any]:
        app = self._target()
        if self._pid is None or not self._alive(self._pid):
            raise AppNotRunning("uygulama çalışmıyor")
        self.wda.post("/wda/apps/activate", {"bundleId": app.bundle_id})
        return {"method": "activate"}

    def open_url(self, url: str) -> dict[str, Any]:
        out = self.simctl.open_url(url)
        if out.rc != 0:
            raise DriverError(f"adres açılamadı: {(out.stderr or out.stdout).strip()[-300:]}")
        return {"method": "openurl"}


def output_folder(run_root: Path, run_id: str) -> Path:
    """Uygulamanın standart çıktısının klasörü: koşu dizini, simülatör oraya yazamıyorsa ev klasörü."""
    folder = (run_root / "tmp" / "ios").resolve()
    return OUTPUT_FALLBACK / run_id if folder.as_posix().startswith(UNWRITABLE) else folder


def profile_size(bundle: str) -> tuple[int, int]:
    """Cihaz türünün ekran boyutu (nokta). Okunamazsa ilk ekran ağacı belirler."""
    try:
        profile = plistlib.loads(Path(bundle, "Contents", "Resources", "profile.plist").read_bytes())
        scale = float(profile["mainScreenScale"])
        return round(profile["mainScreenWidth"] / scale), round(profile["mainScreenHeight"] / scale)
    except Exception:  # biçim Xcode sürümüne bağlı
        return (0, 0)


def environment_checks(simctl: Simctl, wda_path: str = "") -> list[PreflightCheck]:
    if not is_macos():
        return [
            PreflightCheck(
                name="macos",
                ok=False,
                severity="blocker",
                detail="iOS uygulaması yalnızca macOS'ta çalıştırılabilir",
                fix_hint="Bu makinede `aegis static` ile IPA'yı çalıştırmadan inceleyebilirsiniz",
            )
        ]
    checks: list[PreflightCheck] = []
    xcode = shutil.which("xcrun") is not None
    detail = "xcrun bulunamadı"
    if xcode:
        try:
            kind = simctl.pick_iphone("")
            detail = f"{kind.name}, {kind.runtime.rsplit('.', 1)[-1]}"
        except DriverError as exc:
            xcode, detail = False, str(exc)
    checks.append(
        PreflightCheck(
            name="simulator",
            ok=xcode,
            severity="blocker",
            detail=detail,
            fix_hint=None if xcode else "Xcode'u ve bir iOS simülatör çalışma zamanını kurun",
        )
    )
    runner = find_wda(wda_path)
    checks.append(
        PreflightCheck(
            name="webdriveragent",
            ok=runner is not None,
            severity="blocker",
            detail=str(runner.path) if runner is not None else "WebDriverAgent bulunamadı",
            fix_hint=None if runner is not None else wda_hint(),
        )
    )
    return checks


def leftover_simulators(simctl: Simctl) -> list[str]:
    """Yarıda kalan koşuların simülatörleri ("aegis-…")."""
    return [f"{d.name} ({d.udid})" for d in simctl.devices() if d.name.startswith(DEVICE_PREFIX)]
