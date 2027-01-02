"""Android `diagnostics` ve `AndroidDriver` hata yolları testleri (sahte adb ile)."""

from __future__ import annotations

import random
import shlex
import struct
import zipfile
import zlib
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from aegis.core.clock import FakeClock
from aegis.core.config import NetworkSection, RunConfig
from aegis.core.errors import DeviceUnavailable, DriverError, DriverTimeout, InstallFailed
from aegis.core.models import (
    Capability,
    DeviceEventType,
    NetworkMode,
    NetworkSpec,
    Platform,
    ResetLevel,
    TargetSpec,
)
from aegis.drivers.android.adb import CompletedCommand, DeviceSummary, classify_error, parse_devices
from aegis.drivers.android.diagnostics import DoctorFacts, collect, diagnose
from aegis.drivers.android.driver import AndroidDriver
from aegis.drivers.android.install import ApkMeta
from aegis.drivers.android.sdk import SdkTools

from .fakes import FakeAdb, FakeHub, FakeU2, done, fixture

PKG = "com.aegis.target"
EPOCH = 1796848160.0
META = ApkMeta(PKG, "0.0.1", "1", 26, 34, (), True, f"{PKG}.LoginActivity", (f"{PKG}.LoginActivity",))
TOOLS = SdkTools(
    Path("/sdk"),
    Path("/sdk/platform-tools/adb"),
    Path("/sdk/emulator/emulator"),
    (Path("/sdk"),),
)
EMU = tuple(parse_devices(fixture("adb_devices_l_emulator.txt")))


def _png_bytes(rgb: tuple[int, int, int], size: int = 8) -> bytes:
    """Belirtilen tek renk için geçerli PNG baytları üretir."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(kind + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", crc)

    row = b"\x00" + bytes(rgb) * size
    ihdr = struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(row * size))
        + chunk(b"IEND", b"")
    )


def _make_apk(path: Path) -> Path:
    """Manifest girişi içeren en küçük geçerli APK dosyasını yazar."""
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("AndroidManifest.xml", b"\x03\x00")
    return path


class ScriptedAdb(FakeAdb):
    """Gerçek AdbClient hata sınıflandırmasını ve ikili exec-out akışını taklit eden sahte istemci."""

    def __init__(self, serial: str | None = "emulator-5554") -> None:
        super().__init__(serial)
        self.adb_version: tuple[int, int, int] | None = (35, 0, 1)
        self.device_list: list[DeviceSummary] = list(EMU)
        self.list_devices_error: Exception | None = None
        self.pid: str | None = "4242"
        self.installed = False
        self.wall: Callable[[], float] = lambda: EPOCH
        self.offset_s = 0.0
        self.getprop_dump = fixture("getprop_api34_emulator.txt")
        self.locales: dict[str, str] = {"persist.sys.locale": "", "ro.product.locale": "en-US"}
        self.wm_size = "Physical size: 1080x2400\n"
        self.wm_density = "Physical density: 420\n"
        self.exit_info: str | Exception = fixture("dumpsys_exit_info_api34.txt")
        self.system_pid: str | CompletedCommand = "543"
        self.meminfo = fixture("meminfo_api34.txt")
        self.activities_dump = (
            "  Task id #12\n"
            f"    * Hist  #1: ActivityRecord{{1a2b u0 {PKG}/.SettingsActivity t12}}\n"
            f"    * Hist  #0: ActivityRecord{{3c4d u0 {PKG}/.MainActivity t12}}\n"
        )
        self.package_dump = "    versionCode=1 minSdk=26 targetSdk=34\n"
        self.window_dump = ""
        self.stat_ticks = 350
        self.stat_override: str | None = None
        self.am_start_result: CompletedCommand = done("Status: ok\nTotalTime: 250\nLaunchState: COLD\n")
        self.install_result: CompletedCommand | Exception = done("Success\n")
        self.run_as_handler: Callable[[list[str]], CompletedCommand] | None = None
        self.grant_result: CompletedCommand = done("")
        self.uimode_out = "Night mode: no\n"
        self.su = False
        self.exec_out_handler: Callable[[tuple[str, ...]], bytes] | None = None
        self.shell_handler = self._answer

    def version(self) -> tuple[int, int, int] | None:
        return self.adb_version

    def list_devices(self) -> list[DeviceSummary]:
        if self.list_devices_error is not None:
            raise self.list_devices_error
        return list(self.device_list)

    def run(self, *args: str, timeout_s: float | None = None, check: bool = True) -> CompletedCommand:
        self.calls.append(args)
        if self.fail_on and (error := self.fail_on(args)):
            raise error
        if args[0] == "install":
            if isinstance(self.install_result, Exception):
                raise self.install_result
            if self.install_result.rc == 0 and "Success" in self.install_result.stdout:
                self.installed = True
            result = self.install_result
        elif args[0] == "uninstall":
            self.installed = False
            result = done("Success\n")
        else:
            queued = self.responses.get(args[:1]) or self.responses.get(args[:2])
            if queued:
                result = queued.pop(0)
            elif args[0] == "shell":
                result = self._shell(shlex.split(args[1]))
            elif args[:2] == ("reverse", "--list"):
                result = done("".join(f"{self.serial} {k} {v}\n" for k, v in self.reverse.items()))
            elif args[:2] == ("reverse", "--remove"):
                self.reverse.pop(args[2], None)
                result = done()
            elif args[0] == "reverse":
                self.reverse[args[1]] = args[2]
                result = done()
            else:
                result = done()
        if check and result.rc != 0:
            raise classify_error(result)
        return result

    def exec_out(self, *argv: str, timeout_s: float | None = None) -> bytes:
        self.calls.append(("exec-out", *argv))
        if self.fail_on and (error := self.fail_on(("exec-out", *argv))):
            raise error
        if self.exec_out_handler is not None:
            return self.exec_out_handler(argv)
        queued = self.responses.get(("exec-out",))
        return queued.pop(0).stdout.encode() if queued else b""

    def _answer(self, argv: list[str]) -> CompletedCommand | None:
        if argv == ["getprop"]:
            return done(self.getprop_dump)
        if len(argv) == 2 and argv[0] == "getprop":
            val = self.locales.get(argv[1], "")
            return done(f"{val}\n" if val else "")
        if argv[:2] == ["wm", "size"]:
            return done(self.wm_size)
        if argv[:2] == ["wm", "density"]:
            return done(self.wm_density)
        if argv == ["pm", "path", PKG]:
            return done(
                f"package:/data/app/{PKG}/base.apk\n" if self.installed else "",
                rc=0 if self.installed else 1,
            )
        if argv[:2] == ["pm", "path"]:
            return done("", rc=1)
        if argv[:2] == ["pm", "grant"]:
            return self.grant_result
        if argv[:2] == ["dumpsys", "package"]:
            return done(self.package_dump)
        if argv[:2] == ["dumpsys", "window"]:
            return done(self.window_dump)
        if argv == ["pidof", "system_server"]:
            if isinstance(self.system_pid, CompletedCommand):
                return self.system_pid
            return done(f"{self.system_pid}\n" if self.system_pid else "", rc=0 if self.system_pid else 1)
        if argv[:1] == ["pidof"]:
            return done(f"{self.pid}\n" if self.pid else "", rc=0 if self.pid else 1)
        if argv[:2] == ["am", "start"]:
            return self.am_start_result
        if argv[:1] == ["date"]:
            return done(f"{int((self.wall() + self.offset_s) * 1e9)}\n")
        if argv[:1] == ["nproc"]:
            return done("4\n")
        if argv[:2] == ["dumpsys", "meminfo"]:
            return done(self.meminfo)
        if argv[:3] == ["dumpsys", "activity", "activities"]:
            return done(self.activities_dump)
        if argv[:3] == ["dumpsys", "activity", "exit-info"]:
            if isinstance(self.exit_info, Exception):
                raise self.exit_info
            return done(self.exit_info) if self.exit_info else done("", rc=1)
        if argv[:1] == ["cat"] and len(argv) > 1 and argv[1].startswith("/proc/"):
            if self.stat_override is not None:
                return done(self.stat_override)
            fields = f"S 359 359 0 0 -1 4194624 24763 0 14 0 {self.stat_ticks} 0 0 0 10 -10 25 0 4934 0"
            stat = f"{self.pid} (om.aegis.target) {fields}"
            return done(f"{stat}\n{stat}\n")
        if argv[:1] == ["run-as"]:
            if self.run_as_handler is not None:
                return self.run_as_handler(argv)
            return done("0\n1\n2\n3\n")
        if argv[:3] == ["cmd", "uimode", "night"]:
            return done(self.uimode_out)
        if argv[:2] == ["su", "0"]:
            if not self.su:
                return done("", rc=1)
            return done("0\n" if argv[2:] == ["id", "-u"] else "")
        return None


def _build(
    tmp_path: Path,
    screens: list[str] | None = None,
    app: tuple[str, str] = (PKG, ".MainActivity"),
    **android_cfg: Any,
) -> tuple[AndroidDriver, ScriptedAdb, FakeU2, TargetSpec]:
    """Sahte adb, uiautomator2 ve logcat ile izole AndroidDriver oluşturur."""
    adb = ScriptedAdb()
    device = FakeU2(screens or [fixture("ui_compose_main.xml")], app)
    config = RunConfig.model_validate({"platform": {"android": android_cfg}}) if android_cfg else RunConfig()
    clock = FakeClock()
    adb.wall = lambda: EPOCH + clock.now()
    driver = AndroidDriver(
        adb,
        config,
        clock,
        random.Random(7),
        tmp_path / "device_state_guard.json",
        "run-err",
        apk_meta=META,
        u2_connect=lambda _serial: device,
        hub_factory=FakeHub,
        wall=lambda: EPOCH + clock.now(),
    )
    target = TargetSpec(artifact_path=_make_apk(tmp_path / "app.apk"), platform=Platform.ANDROID, app_id=PKG)
    return driver, adb, device, target


def _setup(tmp_path: Path, **android_cfg: Any) -> tuple[AndroidDriver, ScriptedAdb, FakeU2, FakeHub]:
    """Sürücüyü kurulu ve logcat akışı açık duruma getirir."""
    driver, adb, device, target = _build(tmp_path, **android_cfg)
    driver.setup(target, None)
    hub = driver._hub
    assert isinstance(hub, FakeHub)
    return driver, adb, device, hub


# ---------------------------------------------------------------- diagnostics: diagnose() ve collect()
def test_diagnose_unreadable_adb_version_and_empty_search_paths() -> None:
    """Okunamayan adb sürümü engel üretir; aranan yol yoksa ayrıntıda '-' görünür."""
    [missing] = diagnose(DoctorFacts(tools=SdkTools(None, None, None, ())))
    assert missing.name == "adb"
    assert not missing.ok
    assert missing.severity == "blocker"
    assert "aranan: -;" in missing.detail

    checks = {c.name: c for c in diagnose(DoctorFacts(tools=TOOLS, adb_version=None, devices=EMU))}
    assert not checks["adb"].ok
    assert checks["adb"].severity == "blocker"
    assert "okunamadı" in checks["adb"].detail
    assert "34+" in (checks["adb"].fix_hint or "")
    assert "acceleration" not in checks
    assert "avds" in checks


def test_diagnose_permission_denied_and_authorizing_device_states() -> None:
    """İzin reddi ('no permissions') ve onay bekleyen ('authorizing') cihazlar uygun ipucuyla bildirilir."""
    raw = "List of devices attached\nR58M40PERM   no permissions usb:1-2\nR58M40AUTH   authorizing usb:1-3\n"
    devices = tuple(parse_devices(raw))
    checks = {c.name: c for c in diagnose(DoctorFacts(tools=TOOLS, adb_version=(35, 0, 1), devices=devices))}
    assert not checks["device:R58M40PERM"].ok
    assert checks["device:R58M40PERM"].severity == "warning"
    assert "no permissions" in checks["device:R58M40PERM"].detail
    assert "adb kill-server" in (checks["device:R58M40PERM"].fix_hint or "")

    assert not checks["device:R58M40AUTH"].ok
    assert "authorizing" in checks["device:R58M40AUTH"].detail
    assert "bekleyin" in (checks["device:R58M40AUTH"].fix_hint or "")

    assert not checks["device"].ok
    assert checks["device"].severity == "blocker"


def test_collect_without_adb_preserves_unrestored_runs_and_skips_probes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """adb ikilisi bulunamazsa collect() başka araç çağırmadan erken döner."""
    run_dir = tmp_path / "run-1"
    monkeypatch.setattr(
        "aegis.drivers.android.diagnostics.find_sdk_tools",
        lambda: SdkTools(None, None, None, (tmp_path,)),
    )

    def fail_if_called(*_args: object, **_kwargs: object) -> Any:
        raise AssertionError("adb yokken çağrılmamalıydı")

    monkeypatch.setattr("aegis.drivers.android.diagnostics.AdbClient", fail_if_called)
    monkeypatch.setattr("aegis.drivers.android.diagnostics.accel_check", fail_if_called)
    monkeypatch.setattr("aegis.drivers.android.diagnostics.list_avds", fail_if_called)

    facts = collect(unrestored_runs=(run_dir,))
    assert facts.tools.adb is None
    assert facts.devices == ()
    assert facts.unrestored_runs == (run_dir,)
    assert facts.errors == ()


def test_collect_reads_single_device_with_locale_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    """persist.sys.locale boşsa ro.product.locale okunur; check_accel=False iken hızlandırma sorgulanmaz."""
    adb = ScriptedAdb()
    adb.locales = {"persist.sys.locale": "", "ro.product.locale": "tr-TR"}
    monkeypatch.setattr("aegis.drivers.android.diagnostics.find_sdk_tools", lambda: TOOLS)
    monkeypatch.setattr("aegis.drivers.android.diagnostics.AdbClient", lambda _path: adb)
    monkeypatch.setattr("aegis.drivers.android.diagnostics.list_avds", lambda _path: ["aegis30", "aegis34"])

    def fail_accel(_path: Path) -> tuple[bool, str]:
        raise AssertionError("check_accel=False iken accel_check çağrılmamalıydı")

    monkeypatch.setattr("aegis.drivers.android.diagnostics.accel_check", fail_accel)

    facts = collect(check_accel=False)
    assert facts.device is not None
    assert facts.device.api_level == 34
    assert facts.device.density_dpi == 420
    assert facts.locale == "tr-tr"
    assert facts.accel is None
    assert facts.avds == ("aegis30", "aegis34")
    checks = {c.name: c for c in diagnose(facts)}
    assert checks["locale"].ok
    assert checks["device"].ok
    assert not any(c.severity == "blocker" and not c.ok for c in checks.values())


@pytest.mark.parametrize(
    "error",
    [
        DeviceUnavailable("adb: device 'emulator-5554' not found"),
        DriverTimeout("adb zaman aşımı (3 sn): shell getprop"),
    ],
)
def test_collect_records_probe_error_when_device_disconnects_or_times_out(
    monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    """Cihaz getprop sırasında koparsa veya zaman aşımına uğrarsa collect() hatayı probe uyarısı yapar."""
    adb = ScriptedAdb()
    adb.fail_on = lambda args: error if args[0] == "shell" and "getprop" in args[1] else None
    monkeypatch.setattr("aegis.drivers.android.diagnostics.find_sdk_tools", lambda: TOOLS)
    monkeypatch.setattr("aegis.drivers.android.diagnostics.AdbClient", lambda _path: adb)
    monkeypatch.setattr("aegis.drivers.android.diagnostics.list_avds", lambda _path: ["aegis34"])

    facts = collect(check_accel=False)
    assert facts.device is None
    assert facts.locale is None
    assert len(facts.errors) == 1
    assert "cihaz bilgisi okunamadı" in facts.errors[0]
    checks = {c.name: c for c in diagnose(facts)}
    assert not checks["probe"].ok
    assert checks["probe"].severity == "warning"


def test_collect_handles_truncated_getprop_and_wm_outputs(monkeypatch: pytest.MonkeyPatch) -> None:
    """Yarım getprop ve boş wm çıktısında collect() çökmez; eksik API ve dil uyarıya düşer."""
    adb = ScriptedAdb()
    adb.getprop_dump = "[ro.product.model]: [Pixel_7]\n[ro.build.version.release]: [14]\n"
    adb.wm_size = ""
    adb.wm_density = ""
    adb.locales = {"persist.sys.locale": "", "ro.product.locale": ""}
    monkeypatch.setattr("aegis.drivers.android.diagnostics.find_sdk_tools", lambda: TOOLS)
    monkeypatch.setattr("aegis.drivers.android.diagnostics.AdbClient", lambda _path: adb)
    monkeypatch.setattr("aegis.drivers.android.diagnostics.list_avds", lambda _path: [])

    facts = collect(check_accel=False)
    assert facts.device is not None
    assert facts.device.api_level is None
    assert (facts.device.screen_width, facts.device.screen_height) == (0, 0)
    assert facts.locale == "?"
    checks = {c.name: c for c in diagnose(facts)}
    assert not checks["api_level"].ok
    assert checks["api_level"].severity == "warning"
    assert not checks["locale"].ok


def test_collect_reports_adb_list_devices_timeout_instead_of_crashing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """adb daemon takılıp devices -l zaman aşımına uğrarsa doctor/preflight çökmeden hata bildirmelidir."""
    adb = ScriptedAdb()
    adb.list_devices_error = DriverTimeout("adb zaman aşımı (15 sn): devices -l")
    monkeypatch.setattr("aegis.drivers.android.diagnostics.find_sdk_tools", lambda: TOOLS)
    monkeypatch.setattr("aegis.drivers.android.diagnostics.AdbClient", lambda _path: adb)
    monkeypatch.setattr("aegis.drivers.android.diagnostics.list_avds", lambda _path: [])

    facts = collect(check_accel=False)
    assert facts.devices == ()
    assert any("zaman aşımı" in err for err in facts.errors)
    checks = {c.name: c for c in diagnose(facts)}
    assert not checks["device"].ok
    assert not checks["probe"].ok


# ---------------------------------------------------------------- driver: ekran görüntüsü alınamaması
def test_capture_screenshot_falls_back_to_adb_screencap_and_detects_secure_window(tmp_path: Path) -> None:
    """u2 başarısızsa adb screencap yedeği kullanılır; siyah görüntüde pencere FLAG_SECURE sayılır."""
    driver, adb, device, _hub = _setup(tmp_path)
    driver.get_screen()
    device.fail.add("screenshot")

    normal_png = _png_bytes((200, 120, 40))
    adb.exec_out_handler = lambda argv: normal_png if argv == ("screencap", "-p") else b""
    ok_path = driver.capture_screenshot(tmp_path / "shots" / "normal.png")
    assert ok_path.read_bytes() == normal_png
    assert not driver.get_screen().secure_window

    black_png = _png_bytes((0, 0, 0))
    adb.exec_out_handler = lambda argv: black_png if argv == ("screencap", "-p") else b""
    black_path = driver.capture_screenshot(tmp_path / "shots" / "black.png")
    assert black_path.read_bytes() == black_png
    assert driver.get_screen().secure_window


@pytest.mark.parametrize(
    "error",
    [
        DeviceUnavailable("error: device offline"),
        DriverTimeout("adb exec-out zaman aşımı: screencap -p"),
        DriverError("adb komutu başarısız (rc=1): exec-out screencap -p: Permission denied"),
    ],
)
def test_capture_screenshot_propagates_error_when_u2_and_adb_both_fail(
    tmp_path: Path, error: DriverError
) -> None:
    """u2 ve adb screencap birlikte başarısız olursa hata yükselir ve bozuk/boş dosya bırakılmaz."""
    driver, adb, device, _hub = _setup(tmp_path)
    device.fail.add("screenshot")
    adb.fail_on = lambda args: error if args[:2] == ("exec-out", "screencap") else None
    dest = tmp_path / "shots" / "failed.png"

    with pytest.raises(type(error)):
        driver.capture_screenshot(dest)
    assert not dest.exists()


def test_capture_screenshot_with_corrupt_image_does_not_crash_or_flag_secure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Bozuk PNG çıktısı _is_black kontrolünü çökertmez ve ekranı yanlışlıkla FLAG_SECURE saymaz."""
    driver, _adb, device, _hub = _setup(tmp_path)
    driver.get_screen()

    def write_corrupt(filename: str) -> None:
        Path(filename).write_bytes(b"corrupt-not-a-png")

    monkeypatch.setattr(device, "screenshot", write_corrupt)
    dest = driver.capture_screenshot(tmp_path / "shots" / "corrupt.png")
    assert dest.read_bytes() == b"corrupt-not-a-png"
    assert not driver.get_screen().secure_window


# ---------------------------------------------------------------- driver: yarım dumpsys & izin reddi
def test_telemetry_with_truncated_meminfo_and_activities_outputs(tmp_path: Path) -> None:
    """Yarım dumpsys meminfo ve activity çıktıları telemetriyi çökertmeden kısmi ölçüm döndürür."""
    driver, adb, _device, _hub = _setup(tmp_path, telemetry={"gc_settle_ms": 0})
    adb.meminfo = "** MEMINFO in pid 4242 [com.aegis.target] **\n  Native Heap 13419\n"
    first = driver.collect_telemetry()
    assert first.process_alive
    assert first.memory_kb is None
    assert "total_pss_kb" not in first.metrics
    assert "gc_forced" not in first.metrics
    assert "activity_records" not in first.metrics
    assert first.metrics["threads"] == 25.0
    assert first.metrics["open_fds"] == 4.0

    # Eski biçimli TOTAL satırı var ama App Summary/Objects kesik; activities çıktısında Hist satırı yok
    adb.meminfo = "** MEMINFO in pid 4242 [com.aegis.target] **\n        TOTAL    51200    40000\n"
    adb.activities_dump = "ACTIVITY MANAGER ACTIVITIES (dumpsys activity activities)\n  Display #0\n"
    second = driver.collect_telemetry()
    assert second.memory_kb == 51200
    assert second.metrics["total_pss_kb"] == 51200.0
    assert second.metrics["gc_forced"] == 1.0
    assert "java_heap_kb" not in second.metrics
    assert "activities" not in second.metrics
    assert "activity_records" not in second.metrics


def test_telemetry_when_run_as_permission_denied_skips_gc_and_fds(tmp_path: Path) -> None:
    """run-as izin reddi verirse GC ve açık dosya sayısı atlanır; bellek ve iş parçacığı okunur."""
    driver, adb, _device, _hub = _setup(tmp_path, telemetry={"gc_settle_ms": 0})
    adb.run_as_handler = lambda _argv: done("", rc=1, stderr="run-as: Permission denied\n")

    snapshot = driver.collect_telemetry()
    assert snapshot.process_alive
    assert snapshot.memory_kb == 66376
    assert "gc_forced" not in snapshot.metrics
    assert "activity_records" not in snapshot.metrics
    assert "open_fds" not in snapshot.metrics
    assert snapshot.metrics["threads"] == 25.0


def test_telemetry_with_truncated_proc_stat_outputs(tmp_path: Path) -> None:
    """Tek satırlı /proc stat ana thread CPU'sunu atlar; kesik satır CPU ölçümünü çökertmez."""
    driver, adb, _device, _hub = _setup(tmp_path, telemetry={"gc_settle_ms": 0})
    # Yalnız süreç satırı var, ana thread satırı eksik
    base_fields = "S 359 359 0 0 -1 4194624 24763 0 14 0 {ticks} 0 0 0 10 -10 25 0 4934 0"
    adb.stat_override = f"4242 (om.aegis.target) {base_fields.format(ticks=350)}\n"
    first = driver.collect_telemetry()
    assert first.cpu_percent is None
    assert first.metrics["threads"] == 25.0

    driver.clock.advance(2.0)
    # 2 sn'de 100 tick (CLK_TCK=100) → 1 çekirdekte %50, 4 çekirdekte %12.5
    adb.stat_override = f"4242 (om.aegis.target) {base_fields.format(ticks=450)}\n"
    second = driver.collect_telemetry()
    assert second.metrics["cpu_core_percent"] == pytest.approx(50.0)
    assert second.cpu_percent == pytest.approx(12.5)
    assert "main_thread_cpu_percent" not in second.metrics

    # Satır sütun sayısı eksik (kesik çıktı)
    adb.stat_override = "4242 (om.aegis.target) S 359 359\n"
    broken = driver.collect_telemetry()
    assert broken.cpu_percent is None
    assert "threads" not in broken.metrics


@pytest.mark.parametrize(
    ("exit_info_text", "expected_reason"),
    [
        (
            "ApplicationExitInfo #0:\n"
            "  timestamp=2026-12-09 20:30:39.863 pid=4727 process=com.aegis.target\n",
            "UNKNOWN",
        ),
        (
            "ACTIVITY MANAGER PROCESS EXIT INFO (dumpsys activity exit-info)\n  package: com.aegis.target\n",
            None,
        ),
    ],
)
def test_drain_events_with_truncated_exit_info_preserves_process_death(
    tmp_path: Path, exit_info_text: str, expected_reason: str | None
) -> None:
    """Yarım dumpsys exit-info çıktısı süreç ölümü olayını düşürmez ve ayrıştırmayı çökertmez."""
    driver, adb, _device, hub = _setup(tmp_path)
    adb.exit_info = exit_info_text
    driver.clock.advance(85.0)
    hub.push("events", "  1796848239.857   543  1689 I am_proc_died: [0,4727,com.aegis.target,0,2]")
    adb.pid = None

    [event] = driver.drain_events()
    assert event.type is DeviceEventType.PROCESS_DIED
    assert event.pid == 4727
    assert event.metadata.get("exit_reason") == expected_reason
    assert "exit_info_unavailable" not in [n["name"] for n in driver.drain_notices()]


def test_drain_events_exit_info_timeout_warns_once_and_keeps_deaths(tmp_path: Path) -> None:
    """exit-info zaman aşımında ölüm olayları korunur ve unavailable bildirimi yalnızca bir kez düşer."""
    driver, adb, _device, hub = _setup(tmp_path)
    adb.exit_info = DriverTimeout("adb zaman aşımı (15 sn): shell dumpsys activity exit-info")
    driver.clock.advance(85.0)
    hub.push("events", "  1796848239.857   543  1689 I am_proc_died: [0,4727,com.aegis.target,0,2]")
    adb.pid = None

    [first] = driver.drain_events()
    assert (first.type, first.pid) == (DeviceEventType.PROCESS_DIED, 4727)

    driver.clock.advance(10.0)
    hub.push("events", "  1796848246.000   543  1689 I am_proc_died: [0,4728,com.aegis.target,0,2]")
    [second] = driver.drain_events()
    assert (second.type, second.pid) == (DeviceEventType.PROCESS_DIED, 4728)
    assert [n["name"] for n in driver.drain_notices()].count("exit_info_unavailable") == 1


def test_drain_events_system_server_disconnect_does_not_suppress_death(tmp_path: Path) -> None:
    """system_server kopan cihaz hatası verirse süreç ölümü sistem yeniden başlatması sayılmaz."""
    driver, adb, _device, hub = _setup(tmp_path)
    adb.exit_info = ""
    adb.system_pid = CompletedCommand(
        ("adb", "shell", "pidof system_server"),
        1,
        "",
        "adb: device 'emulator-5554' not found\n",
        0.0,
    )
    driver.clock.advance(85.0)
    hub.push("events", "  1796848239.857   543  1689 I am_proc_died: [0,4727,com.aegis.target,0,2]")
    adb.pid = None

    [event] = driver.drain_events()
    assert (event.type, event.pid) == (DeviceEventType.PROCESS_DIED, 4727)
    assert "system_restarted" not in [n["name"] for n in driver.drain_notices()]


# ---------------------------------------------------------------- driver: setup / launch / screen / storage
@pytest.mark.parametrize(
    "package_dump",
    [
        "Packages:\n  Package [com.aegis.target]\n",
        "    versionCode=99 minSdk=26 targetSdk=34\n",
    ],
)
def test_setup_rejects_truncated_or_mismatched_dumpsys_package_version(
    tmp_path: Path, package_dump: str
) -> None:
    """Kurulum doğrulamasında dumpsys package kesikse veya sürüm kodu tutmazsa InstallFailed yükselir."""
    driver, adb, _device, target = _build(tmp_path)
    adb.package_dump = package_dump
    with pytest.raises(InstallFailed, match="doğrulanamadı"):
        driver.setup(target, None)


@pytest.mark.parametrize(
    ("install_outcome", "exc_type"),
    [
        (done("Failure [INSTALL_FAILED_USER_RESTRICTED: Install canceled by user]\n", rc=1), InstallFailed),
        (DriverTimeout("adb zaman aşımı (300 sn): install"), DriverTimeout),
        (DeviceUnavailable("adb: device 'emulator-5554' not found"), DeviceUnavailable),
    ],
)
def test_setup_propagates_install_permission_denial_timeout_and_disconnect(
    tmp_path: Path, install_outcome: CompletedCommand | Exception, exc_type: type[DriverError]
) -> None:
    """Kurulum izin reddi, zaman aşımı veya cihaz kopmasında guard/logcat açmadan ilgili hatayı yükseltir."""
    driver, adb, _device, target = _build(tmp_path)
    adb.install_result = install_outcome
    with pytest.raises(exc_type) as exc_info:
        driver.setup(target, None)
    if isinstance(exc_info.value, InstallFailed):
        assert exc_info.value.code == "INSTALL_FAILED_USER_RESTRICTED"
    assert driver.guard is None
    assert driver._hub is None


def test_setup_aborts_before_install_when_root_or_wireguard_denied(tmp_path: Path) -> None:
    """Root veya WireGuard ön koşulu sağlanmazsa APK kurulmadan ve cihaz ayarı değişmeden hata döner."""
    driver, adb, _device, target = _build(tmp_path)
    driver.config = driver.config.model_copy(
        update={"network": NetworkSection(enabled=True, ca_strategy="system_store_root")}
    )
    proxy_net = NetworkSpec(
        mode=NetworkMode.SYSTEM_PROXY, proxy_host="127.0.0.1", proxy_port=8081, ca_cert_path=tmp_path / "ca"
    )
    with pytest.raises(DriverError, match="root'lu emülatör"):
        driver.setup(target, proxy_net)
    assert not any(call[0] == "install" for call in adb.calls)

    wg_net = NetworkSpec(mode=NetworkMode.WIREGUARD, proxy_host="127.0.0.1", proxy_port=51820)
    (tmp_path / "phys").mkdir()
    phys_driver, phys_adb, _dev, phys_target = _build(tmp_path / "phys")
    phys_adb.serial = "R58M40ABCDE"
    phys_adb.getprop_dump = (
        "[ro.build.version.sdk]: [34]\n[ro.build.version.release]: [14]\n"
        "[ro.product.model]: [Pixel 7]\n[ro.product.cpu.abi]: [arm64-v8a]\n"
    )
    with pytest.raises(DriverError, match="emülatörde"):
        phys_driver.setup(phys_target, wg_net)
    assert not any(call[0] == "install" for call in phys_adb.calls)

    (tmp_path / "nowg").mkdir()
    wg_driver, wg_adb, _dev2, wg_target = _build(tmp_path / "nowg")
    with pytest.raises(DriverError, match="WireGuard uygulaması yok"):
        wg_driver.setup(wg_target, wg_net)
    assert not any(call[0] == "install" for call in wg_adb.calls)


def test_setup_tolerates_sample_files_permission_denied_and_snapshot_timeout(tmp_path: Path) -> None:
    """Örnek dosya yazma izin reddi veya snapshot zaman aşımı kurulumu durdurmaz; bildirim bırakır."""
    driver, adb, _device, target = _build(tmp_path, use_snapshot=True)

    def fail_push_or_save(args: tuple[str, ...]) -> Exception | None:
        if args[0] == "push":
            return DriverError("remote couldn't create file: Permission denied")
        if args[:4] == ("emu", "avd", "snapshot", "save"):
            return DriverTimeout("adb zaman aşımı (120 sn): emu avd snapshot save")
        return None

    adb.fail_on = fail_push_or_save
    app = driver.setup(target, None)
    assert app.app_id == PKG
    assert Capability.RESET_SNAPSHOT not in driver.capabilities()
    names = {n["name"] for n in driver.drain_notices()}
    assert {"sample_files_failed", "snapshot_unavailable"} <= names


def test_setup_handles_truncated_runtime_permissions_and_tolerates_grant_denial(tmp_path: Path) -> None:
    """Yarım dumpsys package izin bloğu okunabildiği kadar alınır; CLEAR_DATA'da pm grant reddi çökertmez."""
    driver, adb, _device, target = _build(tmp_path)
    adb.package_dump = (
        "    versionCode=1 minSdk=26 targetSdk=34\n"
        "    User 0: ceDataInode=1 installed=true\n"
        "      runtime permissions:\n"
        "        android.permission.POST_NOTIFICATIONS: granted=true, flags=[ USER_SET]\n"
        "        android.permission.CAMERA: granted="
    )
    adb.grant_result = done("", rc=1, stderr="SecurityException: Operation not allowed\n")

    driver.setup(target, None)
    driver.reset_app_state(ResetLevel.CLEAR_DATA)
    assert ("shell", f"pm grant {PKG} android.permission.POST_NOTIFICATIONS") in adb.calls


def test_launch_reports_permission_denial_and_tolerates_settings_restore_error(tmp_path: Path) -> None:
    """am start izin reddinde hata verir; ayar geri alma hatası bildirime düşüp başlatmayı sürdürür."""
    driver, adb, _device, _hub = _setup(tmp_path)
    adb.am_start_result = done(
        "",
        rc=1,
        stderr="java.lang.SecurityException: Permission Denial: starting Intent\n",
    )
    with pytest.raises(DriverError, match="Permission Denial"):
        driver.launch()

    adb.am_start_result = done("Status: ok\nTotalTime: 250\nLaunchState: COLD\n")
    adb.uimode_out = "Night mode: unknown\n"
    assert driver.performer is not None
    driver.performer.changed_settings.add("theme")

    driver.launch()
    notices = {n["name"]: n for n in driver.drain_notices()}
    assert "settings_not_restored" in notices
    assert notices["app_start"]["total_ms"] == 250
    assert notices["app_start"]["state"] == "COLD"


def test_get_screen_falls_back_to_dumpsys_window_and_handles_truncated_outputs(tmp_path: Path) -> None:
    """Ağaç ve app_current başarısızsa dumpsys window yedeği kullanılır; kesik XML DriverError verir."""
    driver, adb, device, _hub = _setup(tmp_path)
    device.fail.update({"dump", "app_current"})
    adb.fail_on = lambda args: (
        DriverError("Permission denied") if args[0] == "shell" and "uiautomator dump" in args[1] else None
    )

    adb.window_dump = f"  mCurrentFocus=Window{{1a2b u0 {PKG}/{PKG}.MainActivity}}\n"
    fallback = driver.get_screen()
    assert not fallback.tree_available
    assert fallback.is_target_app
    assert fallback.window_name == ".MainActivity"
    assert fallback.screen_hash == f"s:notree:{PKG}/.MainActivity"

    adb.window_dump = "WINDOW MANAGER WINDOWS (dumpsys window windows)\n  Window #0 Window{abc"
    truncated = driver.get_screen()
    assert not truncated.tree_available
    assert not truncated.is_target_app
    assert (truncated.foreground_app, truncated.window_name) == ("", "")
    assert truncated.screen_hash == "s:notree:/"

    adb.fail_on = None
    device.fail.clear()
    device.screens = [f'<hierarchy><node package="{PKG}"']
    with pytest.raises(DriverError, match="ayrıştırılamadı"):
        driver.get_screen()


def test_scan_storage_reports_run_as_denied_timeout_and_per_file_read_error(tmp_path: Path) -> None:
    """run-as izin reddi/zaman aşımı error'a yazılır; tek dosya hatası kalan taramayı engellemez."""
    driver, adb, _device, _hub = _setup(tmp_path)
    adb.run_as_handler = lambda _argv: done("", rc=1, stderr=f"run-as: package not debuggable: {PKG}\n")
    denied = driver.scan_storage(("AGC-CANARY-1",))
    assert denied.supported
    assert "run-as kullanılamıyor" in (denied.error or "")

    adb.run_as_handler = None
    adb.fail_on = lambda args: (
        DriverTimeout("adb zaman aşımı (30 sn): shell run-as")
        if args[0] == "shell" and args[1].startswith("run-as ")
        else None
    )
    timed_out = driver.scan_storage(("AGC-CANARY-1",))
    assert timed_out.supported
    assert "DriverTimeout" in (timed_out.error or "")

    adb.fail_on = None
    adb.run_as_handler = lambda _argv: done("120 ./shared_prefs/auth.xml\n45 ./files/secret.txt\n")

    def read_store(argv: tuple[str, ...]) -> bytes:
        if argv == ("run-as", PKG, "cat", "files/secret.txt"):
            raise DriverError("Permission denied")
        if argv == ("run-as", PKG, "cat", "shared_prefs/auth.xml"):
            return b'<map><string name="token">AGC-CANARY-1</string></map>\n'
        return b""

    adb.exec_out_handler = read_store
    partial = driver.scan_storage(("AGC-CANARY-1",))
    assert partial.supported
    assert partial.error is None
    assert partial.files_scanned == 1
    assert partial.skipped == ("files/secret.txt: okunamadı (DriverError)",)
    assert len(partial.hits) == 1
    assert partial.hits[0].location == "token"
    assert "AGC-CANARY-1" not in partial.hits[0].excerpt


def test_reconnect_records_notice_when_reverse_reapply_fails(tmp_path: Path) -> None:
    """reconnect() sırasında adb reverse geri yüklenemezse bağlantı True döner ve bildirim bırakılır."""
    driver, adb, _device, target = _build(tmp_path)
    network = NetworkSpec(mode=NetworkMode.SYSTEM_PROXY, proxy_host="127.0.0.1", proxy_port=8081)
    driver.setup(target, network)
    adb.fail_on = lambda args: DeviceUnavailable("error: device offline") if args[0] == "reverse" else None

    assert driver.reconnect() is True
    assert any(n["name"] == "proxy_route_failed" for n in driver.drain_notices())


def test_teardown_continues_cleanup_when_device_disconnects_during_guard_restore(tmp_path: Path) -> None:
    """Cihaz teardown'da koparsa hub ve u2 yine kapatılır; geri alınamayan guard girdileri bildirilir."""
    driver, adb, device, target = _build(tmp_path)
    network = NetworkSpec(mode=NetworkMode.SYSTEM_PROXY, proxy_host="127.0.0.1", proxy_port=8081)
    driver.setup(target, network)
    hub = driver._hub
    assert isinstance(hub, FakeHub)

    def fail_restore(args: tuple[str, ...]) -> Exception | None:
        if args[0] == "reverse" or (args[0] == "shell" and args[1].startswith("settings ")):
            return DeviceUnavailable("adb: device 'emulator-5554' not found")
        return None

    adb.fail_on = fail_restore
    with pytest.raises(DriverError, match="teardown eksik kaldı") as exc_info:
        driver.teardown()
    assert "http_proxy" in str(exc_info.value)
    assert "tcp:8081" in str(exc_info.value)
    assert hub.stopped
    assert ("stop_uiautomator",) in device.log
    assert driver.guard is not None
    assert not driver.guard.data.restored


def test_teardown_cleans_up_hub_u2_and_guard_even_if_force_stop_times_out(tmp_path: Path) -> None:
    """am force-stop zaman aşımına uğrasa da teardown() logcat, u2 ve guard temizliğini tamamlamalıdır."""
    driver, adb, device, hub = _setup(tmp_path)
    adb.fail_on = lambda args: (
        DriverTimeout("adb zaman aşımı (20 sn): shell am force-stop")
        if args[0] == "shell" and "force-stop" in args[1]
        else None
    )

    with pytest.raises(DriverError):
        driver.teardown()
    assert hub.stopped
    assert ("stop_uiautomator",) in device.log
    assert driver.guard is not None
    assert driver.guard.is_clean()
