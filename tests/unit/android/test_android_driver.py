from __future__ import annotations

import dataclasses
import random
import zipfile
from pathlib import Path
from typing import Any

import pytest

from aegis.core.clock import FakeClock
from aegis.core.config import NetworkSection, PermissionDialogPolicy, RunConfig
from aegis.core.errors import DriverError, DriverTimeout, InstallFailed
from aegis.core.models import (
    Action,
    ActionType,
    Capability,
    DeviceEventType,
    NetworkMode,
    NetworkSpec,
    Platform,
    ResetLevel,
    TargetSpec,
)
from aegis.drivers.android.adb import CompletedCommand, parse_devices
from aegis.drivers.android.device_info import read_device_info
from aegis.drivers.android.diagnostics import DoctorFacts
from aegis.drivers.android.driver import AndroidDriver
from aegis.drivers.android.install import ApkMeta
from aegis.drivers.android.sdk import SdkTools

from .fakes import FakeAdb, FakeHub, FakeU2, done, fixture

PKG = "com.aegis.target"
EPOCH = 1796848160.0  # fixture'lardaki cihaz zamanına yakın sahte duvar saati
PERM = "com.google.android.permissioncontroller"
META = ApkMeta(PKG, "0.0.1", "1", 26, 34, (), True, f"{PKG}.LoginActivity", (f"{PKG}.LoginActivity",))


class DeviceAdb(FakeAdb):
    """getprop/wm/pm/dumpsys/pidof/am yanıtları veren sahte cihaz."""

    def __init__(self) -> None:
        super().__init__()
        self.pid: str | None = "4242"
        self.installed = False
        self.wall = lambda: EPOCH
        self.offset_s = 0.0
        self.exit_info = fixture("dumpsys_exit_info_api34.txt")
        self.system_pid = "543"
        self.meminfo = fixture("meminfo_api34.txt")
        self.stat_ticks = 350
        self.su = False  # root'lu emülatör (su 0)
        self.responses[("install",)] = [done("Success\n")] * 10
        self.shell_handler = self._answer

    def run(self, *args: str, timeout_s: float | None = None, check: bool = True) -> Any:
        if args[0] == "install":
            self.installed = True
        if args[0] == "uninstall":
            self.calls.append(args)
            self.installed = False
            return done("Success\n")
        return super().run(*args, timeout_s=timeout_s, check=check)

    def _answer(self, argv: list[str]) -> Any:
        if argv == ["getprop"]:
            return done(fixture("getprop_api34_emulator.txt"))
        if argv[:1] == ["getprop"]:
            return done("en-US\n")
        if argv[:2] == ["wm", "size"]:
            return done("Physical size: 1080x2400\n")
        if argv[:2] == ["pm", "path"]:
            return done(
                f"package:/data/app/{PKG}/base.apk\n" if self.installed else "", rc=0 if self.installed else 1
            )
        if argv[:2] == ["dumpsys", "package"]:
            return done("    versionCode=1 minSdk=26 targetSdk=34\n")
        if argv == ["pidof", "system_server"]:
            return done(f"{self.system_pid}\n" if self.system_pid else "", rc=0 if self.system_pid else 1)
        if argv[:1] == ["pidof"]:
            return done(f"{self.pid}\n" if self.pid else "", rc=0 if self.pid else 1)
        if argv[:2] == ["am", "start"]:
            return done("Status: ok\nTotalTime: 300\n")
        if argv[:1] == ["date"]:
            return done(f"{int((self.wall() + self.offset_s) * 1e9)}\n")
        if argv[:1] == ["nproc"]:
            return done("4\n")
        if argv[:2] == ["dumpsys", "meminfo"]:
            return done(self.meminfo)
        if argv[:3] == ["dumpsys", "activity", "activities"]:
            return done(
                "  Task id #12\n"
                f"    * Hist  #1: ActivityRecord{{1a2b u0 {PKG}/.SettingsActivity t12}}\n"
                f"    * Hist  #0: ActivityRecord{{3c4d u0 {PKG}/.MainActivity t12}}\n"
                "    * Hist  #0: ActivityRecord{5e6f u0 com.android.launcher3/.Launcher t1}\n"
            )
        if argv[:3] == ["dumpsys", "activity", "exit-info"]:
            return done(self.exit_info) if self.exit_info else done("", rc=1)
        if argv[:1] == ["cat"] and argv[1].startswith("/proc/"):
            fields = f"S 359 359 0 0 -1 4194624 24763 0 14 0 {self.stat_ticks} 0 0 0 10 -10 25 0 4934 0"
            stat = f"{self.pid} (om.aegis.target) {fields}"
            return done(f"{stat}\n{stat}\n")
        if argv[:1] == ["run-as"]:
            return done("0\n1\n2\n3\n")
        if argv[:2] == ["su", "0"]:
            if not self.su:
                return done("", rc=1)
            return done("0\n" if argv[2:] == ["id", "-u"] else "")
        return None


def make_apk(path: Path) -> Path:
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("AndroidManifest.xml", b"\x03\x00")
    return path


def build(
    tmp_path: Path, screens: list[str], app: tuple[str, str] = (PKG, ".MainActivity"), **cfg: Any
) -> Any:
    adb = DeviceAdb()
    device = FakeU2(screens, app)
    config = RunConfig.model_validate({"platform": {"android": cfg}}) if cfg else RunConfig()
    clock = FakeClock()
    adb.wall = lambda: EPOCH + clock.now()
    driver = AndroidDriver(
        adb,
        config,
        clock,
        random.Random(3),
        tmp_path / "device_state_guard.json",
        "run1",
        apk_meta=META,
        u2_connect=lambda serial: device,
        hub_factory=FakeHub,
        wall=lambda: EPOCH + clock.now(),
    )
    target = TargetSpec(artifact_path=make_apk(tmp_path / "app.apk"), platform=Platform.ANDROID, app_id=PKG)
    return driver, adb, device, target


def test_capabilities_are_honest(tmp_path: Path) -> None:
    driver, *_ = build(tmp_path, [fixture("ui_compose_main.xml")])
    caps = driver.capabilities()
    assert Capability.UI_TREE in caps
    assert Capability.RAPID_TAP in caps
    assert {Capability.CRASH_EVENTS, Capability.MEMORY_METRICS, Capability.CPU_METRICS} <= caps
    assert Capability.EXIT_REASON in caps  # fixture cihazı API 34
    assert Capability.NETWORK_PROXY in caps
    assert Capability.RESET_SNAPSHOT not in caps
    assert Capability.APP_STORAGE_READ in caps  # A7: debuggable fixture APK → run-as


def test_storage_capability_follows_config_and_debuggable(tmp_path: Path) -> None:
    driver, *_ = build(tmp_path, [fixture("ui_compose_main.xml")])
    driver.config = driver.config.model_copy(
        update={
            "platform": driver.config.platform.model_copy(
                update={
                    "android": driver.config.platform.android.model_copy(
                        update={
                            "storage": driver.config.platform.android.storage.model_copy(
                                update={"scan": False}
                            )
                        }
                    )
                }
            )
        }
    )
    assert Capability.APP_STORAGE_READ not in driver.capabilities()
    assert driver.scan_storage(("x",)).supported is False


def test_full_lifecycle_with_permission_dialog(tmp_path: Path) -> None:
    driver, adb, device, target = build(
        tmp_path, [fixture("ui_permission_dialog.xml"), fixture("ui_compose_main.xml")], app=(PERM, ".Grant")
    )
    with pytest.raises(DriverError, match="setup"):
        driver.get_screen()
    info = driver.setup(target, None)
    assert (info.app_id, info.launcher_entry, info.debuggable) == (PKG, f"{PKG}.LoginActivity", True)
    assert adb.calls[0][:3] == ("install", "-r", "-g")
    assert adb.settings[("global", "window_animation_scale")] == "0"
    assert driver.guard is not None
    assert driver.guard.path.is_file()

    driver.launch()
    device.on_click = lambda x, y: setattr(device, "app", (PKG, ".MainActivity"))
    screen = driver.get_screen()
    assert screen.is_target_app
    assert screen.window_name == ".MainActivity"
    assert screen.screen_hash.startswith("s:")
    [event] = driver.drain_events()
    assert event.type is DeviceEventType.SYSTEM_DIALOG
    assert event.metadata["dialog"] == "permission"
    assert event.metadata["choice"] in {"allow", "deny"}
    assert driver.drain_events() == []

    fab = next(e for e in screen.elements if e.locator.resource_id == "new_note")
    result = driver.perform(
        Action(action_id="A1", type=ActionType.TAP, target=fab.locator, origin="explorer")
    )
    assert result.ok
    rotated = driver.perform(Action(action_id="A2", type=ActionType.ROTATE, origin="stress"))
    assert rotated.ok
    assert driver._screen_size == (2400, 1080)

    telemetry = driver.collect_telemetry()
    assert (telemetry.process_alive, telemetry.pid, telemetry.in_foreground) == (True, 4242, True)
    adb.pid = None
    assert not driver.collect_telemetry().process_alive

    shot = driver.capture_screenshot(tmp_path / "ev" / "s.png")
    assert shot.is_file()
    assert not driver._secure_windows
    device.fail.add("black")
    driver.capture_screenshot(tmp_path / "ev" / "b.png")
    assert ".MainActivity" in driver._secure_windows
    assert driver.get_screen().secure_window

    driver.watch_strings(("canary",))
    driver.teardown()
    driver.teardown()  # idempotent
    assert ("stop_uiautomator",) in device.log
    assert ("global", "window_animation_scale") not in adb.settings  # özgün değer (tanımsız) geri geldi
    assert driver.guard.is_clean()


def test_screen_when_tree_unreadable(tmp_path: Path) -> None:
    driver, _adb, device, target = build(
        tmp_path, [fixture("ui_compose_main.xml")], ui={"fallback_uiautomator_cli": False}
    )
    driver.setup(target, None)
    device.fail.add("dump")
    screen = driver.get_screen()
    assert not screen.tree_available
    assert screen.elements == ()
    assert screen.screen_hash == "s:notree:com.aegis.target/.MainActivity"


def test_reset_levels(tmp_path: Path) -> None:
    driver, adb, _device, target = build(tmp_path, [fixture("ui_compose_main.xml")])
    driver.setup(target, None)
    assert Capability.RESET_SNAPSHOT not in driver.capabilities()  # varsayılan: use_snapshot=false
    driver.reset_app_state(ResetLevel.RESTART)
    assert ("shell", f"am force-stop {PKG}") in adb.calls
    driver.reset_app_state(ResetLevel.CLEAR_DATA)
    assert ("shell", f"pm clear {PKG}") in adb.calls
    driver.reset_app_state(ResetLevel.REINSTALL)
    assert ("uninstall", PKG) in adb.calls
    with pytest.raises(DriverError, match="desteklenmiyor"):
        driver.reset_app_state(ResetLevel.SNAPSHOT)
    via_action = driver.perform(
        Action(action_id="A3", type=ActionType.RESET, params={"level": "restart"}, origin="recovery")
    )
    assert via_action.ok


RUNTIME_PERMS = """    User 0: ceDataInode=1 installed=true
      runtime permissions:
        android.permission.POST_NOTIFICATIONS: granted=true, flags=[ USER_SET|USER_SENSITIVE_WHEN_GRANTED]
        android.permission.CAMERA: granted=false, flags=[ USER_SET]
    install permissions:
      android.permission.INTERNET: granted=true
"""


def test_clear_data_regrants_permissions_and_snapshot_reset(tmp_path: Path) -> None:
    driver, adb, device, target = build(tmp_path, [fixture("ui_compose_main.xml")], use_snapshot=True)
    boot = {
        ("getprop", "sys.boot_completed"): "1\n",
        ("getprop", "init.svc.bootanim"): "stopped\n",
        ("pm", "path", "android"): "package:/system/framework/framework-res.apk\n",
    }

    def answer(argv: list[str]) -> Any:
        if argv[:2] == ["dumpsys", "package"]:
            return done("    versionCode=1 minSdk=26 targetSdk=34\n" + RUNTIME_PERMS)
        if tuple(argv) in boot:
            return done(boot[tuple(argv)])
        return adb._answer(argv)

    adb.shell_handler = answer
    adb.responses[("get-state",)] = [done("device\n")] * 5
    driver.setup(target, None)
    name = driver._snapshot
    assert name is not None
    assert name.startswith("aegis_com.aegis.target_0_")
    assert ("emu", "avd", "snapshot", "save", name) in adb.calls
    assert Capability.RESET_SNAPSHOT in driver.capabilities()
    notices = driver.drain_notices()
    assert {"name": "snapshot_ready", "snapshot": name, "reused": False} in notices

    driver.reset_app_state(ResetLevel.CLEAR_DATA)
    assert ("shell", f"pm grant {PKG} android.permission.POST_NOTIFICATIONS") in adb.calls
    assert not any(
        "CAMERA" in " ".join(c) or "INTERNET" in " ".join(c)
        for c in adb.calls
        if c[0] == "shell" and "grant" in c[1]
    )

    old_hub = driver._hub
    driver.reset_app_state(ResetLevel.SNAPSHOT)
    assert ("emu", "avd", "snapshot", "load", name) in adb.calls
    assert driver._hub is not old_hub
    assert old_hub is not None
    assert old_hub.stopped

    adb.fail_on = lambda args: (
        DriverError("KO: snapshot doesn't exist") if args[:4] == ("emu", "avd", "snapshot", "load") else None
    )
    with pytest.raises(DriverError, match="snapshot'a dönülemedi"):
        driver.reset_app_state(ResetLevel.SNAPSHOT)
    assert Capability.RESET_SNAPSHOT not in driver.capabilities()  # bozuk yükleme bir daha denenmez
    adb.fail_on = None
    device.stop_uiautomator = lambda: (_ for _ in ()).throw(RuntimeError("x"))  # type: ignore[method-assign]
    assert driver.reconnect() is True
    driver._u2_connect = lambda serial: (_ for _ in ()).throw(RuntimeError("bağlanamadı"))
    assert driver.reconnect() is False
    assert driver.drain_notices()[-1]["name"] == "reconnect_failed"


def test_install_not_verified(tmp_path: Path) -> None:
    driver, adb, _device, target = build(tmp_path, [fixture("ui_compose_main.xml")])
    adb.shell_handler = lambda argv: done("", rc=1) if argv[:2] == ["pm", "path"] else adb._answer(argv)
    with pytest.raises(InstallFailed, match="doğrulanamadı"):
        driver.setup(target, None)


def test_teardown_reports_errors(tmp_path: Path) -> None:
    driver, _adb, device, target = build(tmp_path, [fixture("ui_compose_main.xml")])
    driver.setup(target, None)

    def broken() -> None:
        raise RuntimeError("bağlantı koptu")

    device.stop_uiautomator = broken  # type: ignore[method-assign]
    with pytest.raises(DriverError, match="uiautomator durdurulamadı"):
        driver.teardown()
    (tmp_path / "x").mkdir()
    fresh, *_ = build(tmp_path / "x", [fixture("ui_compose_main.xml")])
    fresh.teardown()  # setup hiç çağrılmadı: sorunsuz


def _facts(**overrides: Any) -> DoctorFacts:
    base: dict[str, Any] = {
        "tools": SdkTools(Path("sdk"), Path("adb"), Path("emu"), ()),
        "adb_version": (36, 0, 2),
        "devices": tuple(parse_devices(fixture("adb_devices_l_emulator.txt"))),
        "device": read_device_info(DeviceAdb()),
        "locale": "en-us",
    }
    base.update(overrides)
    return DoctorFacts(**base)


def test_preflight(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("aegis.drivers.android.driver.collect", lambda **_: _facts())
    driver, adb, device, _target = build(tmp_path, [fixture("ui_compose_main.xml")])
    report = driver.preflight()
    names = {c.name: c for c in report.checks}
    assert not report.blocked
    assert {"adb", "device", "api_level", "apk_min_sdk", "locale", "uiautomator2"} <= set(names)
    assert names["locale"].ok

    def refuse(serial: str) -> Any:
        raise ConnectionError("sunucu yok")

    broken = AndroidDriver(
        adb,
        RunConfig(),
        FakeClock(),
        random.Random(0),
        tmp_path / "g.json",
        "r",
        apk_meta=META,
        u2_connect=refuse,
    )
    report = broken.preflight()
    assert report.blocked
    assert any(c.name == "uiautomator2" and not c.ok for c in report.checks)

    monkeypatch.setattr("aegis.drivers.android.driver.collect", lambda **_: _facts(devices=()))
    offline = AndroidDriver(
        FakeAdb(serial=None),
        RunConfig(),
        FakeClock(),
        random.Random(0),
        tmp_path / "g2.json",
        "r",
        apk_meta=META,
        u2_connect=lambda s: device,
    )
    report = offline.preflight()
    assert report.blocked
    assert "uiautomator2" not in {c.name for c in report.checks}
    with pytest.raises(DriverError, match="cihaz seçilmedi"):
        offline._connect()


# ---------------------------------------------------------------- A5: olaylar ve telemetri
def _setup(tmp_path: Path, **kw: Any) -> Any:
    driver, adb, _device, target = build(tmp_path, [fixture("ui_compose_main.xml")], **kw)
    driver.setup(target, None)
    hub = driver._hub
    assert isinstance(hub, FakeHub)
    return driver, adb, hub


def test_clock_offset_and_api_gated_exit_reason(tmp_path: Path) -> None:
    driver, adb, *_ = build(tmp_path, [fixture("ui_compose_main.xml")])
    adb.offset_s = 2.5
    assert driver.device_info().clock_offset_ms == pytest.approx(2500, abs=1)
    old, old_adb, *_ = build(tmp_path, [fixture("ui_compose_main.xml")])
    old_adb.shell_handler = lambda argv: (
        done(fixture("getprop_api29_device.txt")) if argv == ["getprop"] else old_adb._answer(argv)
    )
    assert Capability.EXIT_REASON not in old.capabilities()
    unreachable, un_adb, *_ = build(tmp_path, [fixture("ui_compose_main.xml")])
    un_adb.fail_on = lambda args: DriverError("cihaz yok")
    assert Capability.CRASH_EVENTS in unreachable.capabilities()
    assert Capability.EXIT_REASON not in unreachable.capabilities()


def test_setup_starts_logcat_and_teardown_stops(tmp_path: Path) -> None:
    driver, _adb, hub = _setup(tmp_path)
    assert hub.started
    assert hub.cleared
    driver.watch_strings(("AGC-1",))
    assert hub.watch == ("AGC-1",)
    driver.teardown()
    assert hub.stopped


def test_setup_grants_all_files_access_only_with_runtime_grants(tmp_path: Path) -> None:
    """A17: "tüm dosyalara erişim" appop'u `install -g` ile verilmiyor; keşif izin ekranında takılıyordu."""
    _driver, adb, _hub = _setup(tmp_path)
    assert f"appops set {PKG} MANAGE_EXTERNAL_STORAGE allow" in _shells(adb)
    (tmp_path / "off").mkdir()
    _off, adb_off, _ = _setup(tmp_path / "off", grant_runtime_permissions=False)
    assert not any(c.startswith("appops") for c in _shells(adb_off))


def test_special_access_goes_only_to_apps_that_ask(tmp_path: Path) -> None:
    """(ADR 0071) YtAlarm bu izinler verilmeden ilk ekranından ilerletmiyordu."""
    driver, adb, *_, target = build(tmp_path, [fixture("ui_compose_main.xml")])
    driver.apk_meta = dataclasses.replace(META, permissions=("android.permission.SCHEDULE_EXACT_ALARM",))
    driver.setup(target, None)
    grant = f"appops set {PKG} SCHEDULE_EXACT_ALARM allow"
    assert _shells(adb).count(grant) == 1
    assert not any("SYSTEM_ALERT_WINDOW" in c or "FULL_SCREEN" in c for c in _shells(adb))
    driver.reset_app_state(ResetLevel.CLEAR_DATA)
    assert _shells(adb).count(grant) == 2


def test_sample_files_are_pushed_and_removed(tmp_path: Path) -> None:
    driver, adb, _hub = _setup(tmp_path)
    pushed = [c[2] for c in adb.calls if c[0] == "push"]
    assert len(pushed) == 4
    assert all(p.startswith("/storage/emulated/0/Download/aegis-ornek.") for p in pushed)
    driver.teardown()
    assert [c for c in _shells(adb) if c.startswith("rm -f ")] == [f"rm -f {p}" for p in reversed(pushed)]


def test_sample_files_never_reach_a_physical_device(tmp_path: Path) -> None:
    driver, adb, *_, target = build(tmp_path, [fixture("ui_compose_main.xml")])
    driver._device = driver.device_info().model_copy(update={"is_emulator": False})
    driver.setup(target, None)
    assert not any(c[0] == "push" for c in adb.calls)


def test_crash_drained_as_single_event_after_process_death(tmp_path: Path) -> None:
    driver, adb, hub = _setup(tmp_path)
    driver.clock.advance(6.0)  # cihaz zamanı ≈ 1796848166 (fixture)
    hub.push("crash", fixture("logcat/java_crash.txt"))
    events_txt = fixture("logcat/am_events.txt").splitlines()
    hub.push("events", "\n".join(events_txt[:4]))  # proc_start, am_crash, proc_died
    adb.pid = None
    events = driver.drain_events()
    assert [e.type for e in events] == [DeviceEventType.CRASH_MANAGED]
    crash = events[0]
    assert crash.pid == 4125
    assert crash.metadata["confirmed_by"] == ["am_crash"]
    assert crash.metadata["exception"] == "java.lang.IllegalArgumentException"
    assert crash.timestamp <= driver.clock.now()
    assert driver.drain_events() == []


def test_unexplained_death_enriched_from_exit_info(tmp_path: Path) -> None:
    driver, adb, hub = _setup(tmp_path)
    driver.clock.advance(80.0)
    died = next(
        line for line in fixture("logcat/am_events.txt").splitlines() if "am_proc_died: [0,4727" in line
    )
    hub.push("events", died)
    adb.pid = None
    [event] = driver.drain_events()
    assert event.type is DeviceEventType.PROCESS_DIED
    assert (event.pid, event.metadata["exit_reason"], event.metadata["exit_status"]) == (4727, "SIGNALED", 9)


def test_missed_native_crash_recovered_from_exit_info(tmp_path: Path) -> None:
    """Logcat akışı koptu: yalnızca pidof ölümü gördü → exit-info CRASH_NATIVE doğru türü verir."""
    driver, adb, _hub = _setup(tmp_path)
    adb.pid = "4441"
    driver.drain_events()
    adb.pid = None
    driver.clock.advance(5.0)
    [event] = driver.drain_events()
    assert event.type is DeviceEventType.CRASH_NATIVE
    assert (event.pid, event.metadata["source"], event.metadata["signal"]) == (4441, "exit_info", "SIGABRT")


@pytest.mark.parametrize(("system_pid", "dead"), [("543", True), ("9001", False), ("", False)])
def test_system_restart_is_not_an_app_death(tmp_path: Path, system_pid: str, dead: bool) -> None:
    """Android yeniden başlayınca bütün uygulamalar kapanır (geniş tur 52019580116)."""
    driver, adb, _hub = _setup(tmp_path)
    adb.pid = "5151"  # 4242'yi kurulumdaki force-stop işaretledi
    driver.drain_events()
    adb.pid, adb.exit_info, adb.system_pid = None, "", system_pid
    events = driver.drain_events()
    driver.clock.advance(10.0)
    events += driver.drain_events()
    assert (DeviceEventType.PROCESS_DIED in {e.type for e in events}) is dead
    assert ("system_restarted" in {n["name"] for n in driver.drain_notices()}) is not dead


def test_tool_force_stop_is_not_a_death(tmp_path: Path) -> None:
    driver, adb, hub = _setup(tmp_path)
    driver.reset_app_state(ResetLevel.RESTART)  # pidof 4242 işaretlenir
    hub.push(
        "events",
        "  1796848160.100   543   602 I am_kill : "
        "[0,4242,com.aegis.target,0,stop com.aegis.target due to from pid 9]",
    )
    adb.pid = "4300"
    driver.clock.advance(5.0)
    assert driver.drain_events() == []


def test_benign_exit_reason_drops_death_and_unavailable_exit_info_notice(tmp_path: Path) -> None:
    driver, adb, hub = _setup(tmp_path)
    driver.clock.advance(80.0)
    hub.push(
        "events",
        "  1796848233.932   543  2473 I am_kill : "
        "[0,4665,com.aegis.target,0,stop com.aegis.target due to from pid 4707]",
    )
    adb.pid = None
    assert driver.drain_events() == []  # exit-info: USER_REQUESTED (araç dışı force-stop)
    adb.exit_info = ""
    hub.push("events", "  1796848239.857   543  1689 I am_proc_died: [0,4727,com.aegis.target,0,2]")
    driver.clock.advance(5.0)
    [event] = driver.drain_events()
    assert event.type is DeviceEventType.PROCESS_DIED
    hub.notices.append({"name": "log_stream_restarted", "stream": "crash", "attempt": 1})
    names = [n["name"] for n in driver.drain_notices()]
    assert names == ["exit_info_unavailable", "log_stream_restarted"]
    assert driver.drain_notices() == []


def test_telemetry_memory_cpu_and_fds(tmp_path: Path) -> None:
    driver, adb, _hub = _setup(tmp_path, telemetry={"gc_settle_ms": 0})  # CPU aralığı tam 2 sn kalsın
    first = driver.collect_telemetry()
    assert first.memory_kb == 66376
    assert first.metrics["activities"] == 2
    assert first.metrics["java_heap_kb"] == 10088
    assert first.metrics["threads"] == 25
    assert first.metrics["open_fds"] == 4
    assert first.cpu_percent is None  # ilk örnek
    driver.clock.advance(2.0)
    adb.stat_ticks += 100  # 2 sn'de 100 tick = bir çekirdeğin %50'si
    second = driver.collect_telemetry()
    assert second.metrics["cpu_core_percent"] == pytest.approx(50.0)
    assert second.metrics["main_thread_cpu_percent"] == pytest.approx(50.0)
    assert second.cpu_percent == pytest.approx(12.5)  # 4 çekirdeğe normalize
    adb.pid = None
    dead = driver.collect_telemetry()
    assert (dead.process_alive, dead.memory_kb, dead.metrics) == (False, None, {})


def _shells(adb: Any) -> list[str]:
    return [c[1] for c in adb.calls if c[0] == "shell"]


def test_telemetry_forces_gc_before_meminfo_on_debuggable_app(tmp_path: Path) -> None:
    driver, adb, _hub = _setup(tmp_path)
    adb.calls.clear()
    before = driver.clock.now()
    snapshot = driver.collect_telemetry()
    shells = _shells(adb)
    gc = shells.index(f"run-as {PKG} kill -10 4242")
    assert gc < next(i for i, c in enumerate(shells) if c.startswith("dumpsys meminfo"))
    assert snapshot.metrics["gc_forced"] == 1.0
    assert snapshot.metrics["activity_records"] == 2.0  # yalnızca hedef paketin yığın kayıtları
    assert driver.clock.now() - before == pytest.approx(0.1)  # gc_settle_ms

    (tmp_path / "off").mkdir()
    off, adb_off, _ = _setup(tmp_path / "off", telemetry={"gc_before_meminfo": False, "fd_metrics": False})
    adb_off.calls.clear()
    off_metrics = off.collect_telemetry().metrics
    assert "gc_forced" not in off_metrics
    assert "activity_records" not in off_metrics  # GC'siz sayı zaten kullanılmıyor
    assert not any(c.startswith("run-as") for c in _shells(adb_off))


def test_telemetry_forces_gc_with_root_on_emulator_for_release_app(tmp_path: Path) -> None:
    """ADR 0038: release APK'da run-as yok; root'lu emülatörde `su 0 kill -10` (bir kez root sorulur)."""
    driver, adb, _hub = _setup(tmp_path)
    assert driver._app is not None
    driver._app = driver._app.model_copy(update={"debuggable": False})
    adb.su = True
    adb.calls.clear()
    assert driver.collect_telemetry().metrics["gc_forced"] == 1.0
    assert driver.collect_telemetry().metrics["gc_forced"] == 1.0
    shells = _shells(adb)
    assert shells.count("su 0 id -u") == 1
    assert shells.count("su 0 kill -10 4242") == 2
    assert not any(c.startswith("run-as") and "kill" in c for c in shells)

    (tmp_path / "noroot").mkdir()
    plain, adb_plain, _ = _setup(tmp_path / "noroot")
    assert plain._app is not None
    plain._app = plain._app.model_copy(update={"debuggable": False})
    adb_plain.calls.clear()
    assert "gc_forced" not in plain.collect_telemetry().metrics
    assert not any("kill" in c for c in _shells(adb_plain))


def test_save_files_are_read_as_the_app_or_as_root(tmp_path: Path) -> None:
    """ADR 0060: debuggable uygulamada `run-as`, değilse root'lu emülatörde `su 0`; yoksa bakılmaz."""
    driver, adb, _hub = _setup(tmp_path)
    assert driver._app is not None

    def reader(debuggable: bool) -> str | None:
        assert driver._app is not None
        driver._app = driver._app.model_copy(update={"debuggable": debuggable})
        watch = driver._save_watch("com.x")
        return watch._prefix[0] if watch is not None else None

    assert reader(debuggable=True) == "run-as"
    assert reader(debuggable=False) is None
    adb.su, driver._root_cache = True, None
    assert reader(debuggable=False) == "su"
    off = driver.cfg.stress.model_copy(update={"check_saves": False})
    driver.cfg = driver.cfg.model_copy(update={"stress": off})
    assert reader(debuggable=True) is None


def test_drain_log_lines_keeps_only_target_pids_in_host_time(tmp_path: Path) -> None:
    driver, _adb, hub = _setup(tmp_path)
    assembler = driver._assembler
    assert assembler is not None
    assembler.pids.started(4242)
    now = driver._device_now()
    hub.push_context(
        f"  {now - 1:.3f}  4242  4242 D AegisLogin: login a@b.c gizli\n"
        f"  {now - 1:.3f}  77  77 I OtherApp: gürültü\n"
        "--------- beginning of main"
    )
    lines = driver.drain_log_lines()
    assert [line.text for line in lines] == ["D/AegisLogin(4242): login a@b.c gizli"]
    assert lines[0].timestamp == pytest.approx(driver.clock.now() - 1, abs=0.05)
    assert driver.drain_log_lines() == []


@pytest.mark.parametrize(("error", "died"), [("adb: device 'emulator-5554' not found", False), ("", True)])
def test_lost_device_is_not_a_process_death(tmp_path: Path, error: str, died: bool) -> None:
    """Turda görüldü: emülatör kapandı, boş `pidof` çıktısı uygulamanın ölümü sayıldı (STAB-DEATH-001)."""
    driver, adb, _hub = _setup(tmp_path)
    adb.exit_info = ""  # kopan cihazdan ölüm nedeni de okunamaz
    adb.pid = "5151"  # 4242'yi kurulumdaki force-stop işaretledi
    driver.collect_telemetry()  # süreç canlı görüldü
    driver.drain_events()
    answer = adb.shell_handler
    lost = CompletedCommand(("adb", "shell", "pidof"), 1, "", error, 0.0)
    adb.shell_handler = lambda argv: lost if argv == ["pidof", PKG] else answer(argv)
    events = driver.drain_events()
    driver.clock.sleep(10)
    events += driver.drain_events()
    assert (DeviceEventType.PROCESS_DIED in {e.type for e in events}) is died


def test_stuck_pidof_is_retried_once(tmp_path: Path) -> None:
    driver, adb, *_ = build(tmp_path, [fixture("ui_compose_main.xml")])
    stuck = iter([DriverTimeout("takıldı"), None, DriverTimeout("takıldı"), DriverTimeout("takıldı")])
    adb.fail_on = lambda args: next(stuck, None) if "pidof" in args[-1] else None
    assert driver._pidofs(PKG) == (int(adb.pid),)
    with pytest.raises(DriverTimeout):  # ikinci kez de takılırsa kurtarma devralır
        driver._pidofs(PKG)


def test_setup_routes_to_proxy_before_launch(tmp_path: Path) -> None:
    driver, adb, _, target = build(tmp_path, [fixture("ui_compose_main.xml")])
    network = NetworkSpec(mode=NetworkMode.SYSTEM_PROXY, proxy_host="127.0.0.1", proxy_port=8081)
    driver.setup(target, network)
    assert adb.settings[("global", "http_proxy")] == "127.0.0.1:8081"
    assert adb.reverse == {"tcp:8081": "tcp:8081"}
    adb.reverse.clear()
    assert driver.reconnect()
    assert adb.reverse == {"tcp:8081": "tcp:8081"}

    driver.release_network()
    driver.release_network()  # yinelenebilir
    assert ("global", "http_proxy") not in adb.settings
    assert adb.reverse == {}
    assert driver.reconnect()
    assert adb.reverse == {}  # ölü proxy'ye yeniden bağlanmaz
    driver.teardown()
    assert driver.guard is not None
    assert driver.guard.is_clean()


def test_system_ca_starts_before_launch_and_follows_reinstall(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    log: list[tuple[str, int]] = []

    class FakeSystemCa:
        alive = True

        def __init__(self, *_: object) -> None: ...

        @staticmethod
        def check_root(_: object) -> None:
            log.append(("root", 0))

        def start(self, uid: int) -> None:
            log.append(("start", uid))

        def stop_watcher(self) -> None:
            log.append(("stop", 0))

        def notices(self) -> list[dict[str, object]]:
            return []

    monkeypatch.setattr("aegis.drivers.android.driver.SystemCa", FakeSystemCa)
    driver, adb, _, target = build(tmp_path, [fixture("ui_compose_main.xml")])
    driver.config = driver.config.model_copy(
        update={"network": NetworkSection(enabled=True, ca_strategy="system_store_root")}
    )
    uids = iter(["10282", "10283", "10283"])
    original = adb.shell_handler

    def handler(argv: list[str]) -> CompletedCommand | None:
        if argv[:4] == ["pm", "list", "packages", "-U"]:
            return done(f"package:{PKG}.other uid:1\npackage:{PKG} uid:{next(uids)}\n")
        return original(argv) if original else None

    adb.shell_handler = handler
    network = NetworkSpec(
        mode=NetworkMode.SYSTEM_PROXY, proxy_host="127.0.0.1", proxy_port=8081, ca_cert_path=tmp_path / "ca"
    )
    driver.setup(target, network)
    assert log == [("root", 0), ("start", 10282)]
    driver.reset_app_state(ResetLevel.REINSTALL)
    assert log[-1] == ("start", 10283)
    FakeSystemCa.alive = False  # adb koptu, izleyici öldü
    assert driver.reconnect()
    assert len(log) == 4
    driver.release_network()
    assert driver.reconnect()
    assert len(log) == 4  # proxy gitti: yeniden başlatılmaz
    driver.teardown()
    assert log[-1] == ("stop", 0)


def test_release_network_reports_adb_errors(tmp_path: Path) -> None:
    driver, adb, _, target = build(tmp_path, [fixture("ui_compose_main.xml")])
    driver.release_network()  # setup öncesi: yapılacak bir şey yok
    driver.setup(target, NetworkSpec(mode=NetworkMode.SYSTEM_PROXY, proxy_host="127.0.0.1", proxy_port=8081))
    adb.fail_on = lambda args: DriverError("adb koptu") if args[0] == "reverse" else None
    with pytest.raises(DriverError, match="geri alınamadı"):
        driver.release_network()
    assert driver.reconnect()
    adb.fail_on = None
    driver.teardown()  # kalan girdi burada geri yüklenir
    assert driver.guard.is_clean()


def test_app_always_starts_in_natural_orientation(tmp_path: Path) -> None:
    """Yatayda çöken uygulama yeniden başlatılınca Android `user_rotation`'ı yataya çevirir (API 34)."""
    driver, adb, device, target = build(tmp_path, [fixture("ui_compose_main.xml")])
    driver.setup(target, None)

    def turned() -> int:
        return device.log.count(("orientation", "n"))

    driver.launch()
    assert turned() == 0  # yön zaten doğal: dokunulmaz
    for start in (driver.launch, lambda: driver.reset_app_state(ResetLevel.CLEAR_DATA)):
        before = turned()
        adb.settings[("system", "user_rotation")] = "1"
        start()
        assert turned() == before + 1
    assert [n["name"] for n in driver.drain_notices()].count("orientation_reset") == 2
    device.fail.add("orientation")
    driver.launch()  # yön kurulamasa da koşu sürer
    assert "orientation_not_reset" in [n["name"] for n in driver.drain_notices()]


def test_dialog_is_closed_through_adb_when_uiautomator_does_not_answer(tmp_path: Path) -> None:
    driver, adb, device, target = build(
        tmp_path, [fixture("ui_permission_dialog.xml"), fixture("ui_compose_main.xml")], app=(PERM, ".Grant")
    )
    driver.setup(target, None)
    device.fail.add("click")
    driver.get_screen()
    x, y = next(entry[1:] for entry in device.log if entry[0] == "click")
    assert [c for c in adb.calls if f"input tap {x} {y}" in " ".join(c)]
    [event] = driver.drain_events()
    assert event.type is DeviceEventType.SYSTEM_DIALOG


def test_vpn_consent_is_cancelled_and_exploration_returns_to_the_app(tmp_path: Path) -> None:
    driver, _adb, device, target = build(
        tmp_path,
        [fixture("ui_vpn_dialog.xml"), fixture("ui_compose_main.xml")],
        app=("com.android.vpndialogs", ".ConfirmDialog"),
    )
    driver.setup(target, None)
    device.on_click = lambda x, y: setattr(device, "app", (PKG, ".MainActivity"))
    assert driver.get_screen().is_target_app
    assert ("click", 690, 1503) in device.log  # "İptal"; "Tamam" değil
    [event] = driver.drain_events()
    assert event.metadata["dialog"] == "vpn_consent"
    assert event.metadata["choice"] == "cancel"


def test_system_dialog_of_another_app_is_marked() -> None:
    """A17 3. tur: başlatıcının ANR diyaloğu hedef uygulamaya yazılmaz (metin uygulama adıyla başlar)."""
    from dataclasses import replace
    from types import SimpleNamespace

    from aegis.drivers.android.system_dialogs import DialogKind, SystemDialog

    host = SimpleNamespace(apk_meta=replace(META, label="AegisTarget"))
    other = SystemDialog(DialogKind.APP_ANR, "android", "Pixel Launcher isn't responding")
    own = SystemDialog(DialogKind.APP_ANR, "android", "AegisTarget isn't responding")
    permission = SystemDialog(DialogKind.PERMISSION, "com.android.permissioncontroller", "Allow?")
    assert AndroidDriver._other_app(host, other) is True  # type: ignore[arg-type]
    assert AndroidDriver._other_app(host, own) is False  # type: ignore[arg-type]
    assert AndroidDriver._other_app(host, permission) is False  # type: ignore[arg-type]
    unknown = SimpleNamespace(apk_meta=META)  # ad okunamadı: hedefe ait sayılır
    assert AndroidDriver._other_app(unknown, other) is False  # type: ignore[arg-type]


def test_frames_are_counted_only_on_a_game_screen(tmp_path: Path) -> None:
    """ADR 0058: ağacı olan ekranda ek sorgu yapılmaz."""
    driver, adb, _hub = _setup(tmp_path)
    layer = f"SurfaceView[{PKG}/{PKG}.MainActivity](BLAST)#9"
    records = ["16666666", "1\t1000000000\t1", "1\t1100000000\t1"]
    answer = adb.shell_handler

    def handler(argv: list[str]) -> Any:
        if argv[:2] == ["dumpsys", "SurfaceFlinger"]:
            return done(layer if argv[2] == "--list" else "\n".join(records))
        return answer(argv)

    adb.shell_handler = handler
    screen = driver.get_screen()
    driver._last_screen = screen.model_copy(update={"tree_available": True})
    adb.calls.clear()
    assert "surface_new_frames" not in driver.collect_telemetry().metrics
    assert not any("SurfaceFlinger" in c for c in _shells(adb))
    driver._last_screen = screen.model_copy(update={"tree_available": False})
    assert "surface_new_frames" not in driver.collect_telemetry().metrics  # ilk bakış
    records.append("1\t1200000000\t1")
    records.append("1\t1300000000\t1")
    metrics = driver.collect_telemetry().metrics
    assert (metrics["surface_new_frames"], metrics["surface_fps"]) == (2.0, 10.0)
    assert driver.collect_telemetry().metrics["surface_new_frames"] == 0.0


@pytest.mark.parametrize(
    ("abis", "ceviri"), [(("arm64-v8a",), True), (("arm64-v8a", "x86_64"), False), ((), False)]
)
def test_arm_only_app_on_x86_marks_native_crashes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, abis: tuple[str, ...], ceviri: bool
) -> None:
    monkeypatch.setattr("aegis.drivers.android.driver.collect", lambda **_: _facts())
    driver, adb, _hub = _setup(tmp_path)
    driver.apk_meta = dataclasses.replace(META, abis=abis)
    driver.preflight()
    assert any(n["name"] == "translated_abi" for n in driver.drain_notices()) is ceviri
    adb.pid = "4441"
    driver.drain_events()
    adb.pid = None
    driver.clock.advance(5.0)
    [event] = driver.drain_events()
    assert event.type is DeviceEventType.CRASH_NATIVE
    assert event.metadata.get("translated", False) is ceviri


@pytest.mark.parametrize(
    ("listing", "missing"),
    [
        ("feature:reqGlEsVersion=0x30000\nfeature:android.hardware.camera\n", ["android.hardware.nfc"]),
        ("feature:android.hardware.nfc\n", None),
        ("", None),  # liste okunamadı
    ],
)
def test_required_hardware_the_device_lacks_marks_crashes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, listing: str, missing: list[str] | None
) -> None:
    monkeypatch.setattr("aegis.drivers.android.driver.collect", lambda **_: _facts())
    driver, adb, _hub = _setup(tmp_path)
    driver.apk_meta = dataclasses.replace(META, required_features=("android.hardware.nfc",))
    answer = adb.shell_handler or adb._answer
    adb.shell_handler = lambda argv: done(listing) if argv[:3] == ["pm", "list", "features"] else answer(argv)
    driver.preflight()
    notes = [n["features"] for n in driver.drain_notices() if n["name"] == "missing_features"]
    assert notes == ([missing] if missing else [])
    adb.pid = "4441"
    driver.drain_events()
    adb.pid = None
    driver.clock.advance(5.0)
    [event] = driver.drain_events()
    assert event.type is DeviceEventType.CRASH_NATIVE
    assert event.metadata.get("missing_features") == missing


@pytest.mark.parametrize(("emulator", "choice"), [(True, "allow"), (False, "deny")])
def test_bluetooth_request_is_answered_and_undone(tmp_path: Path, emulator: bool, choice: str) -> None:
    """ADR 0079: emülatörde izin politikası, telefonda her zaman ret; açılan Bluetooth sonunda kapatılır."""
    driver, _, device, target = build(
        tmp_path,
        [fixture("ui_bluetooth_enable.xml"), fixture("ui_compose_main.xml")],
        app=("com.android.settings", ".bluetooth.RequestPermissionActivity"),
    )
    driver.setup(target, None)
    allow = PermissionDialogPolicy(allow=1.0, deny=0.0)
    driver.cfg = driver.cfg.model_copy(update={"permission_dialog_policy": allow})
    driver._device = driver.device_info().model_copy(update={"is_emulator": emulator})
    clicks: list[tuple[int, int]] = []

    def click(x: int, y: int) -> None:
        clicks.append((x, y))
        device.app = (PKG, ".MainActivity")

    device.on_click = click
    assert driver.get_screen().is_target_app
    event = next(e for e in driver.drain_events() if e.type is DeviceEventType.SYSTEM_DIALOG)
    assert (event.metadata["dialog"], event.metadata["choice"]) == ("bluetooth", choice)
    assert len(clicks) == 1
    assert driver.guard is not None
    assert [e.kind for e in driver.guard.data.entries].count("bluetooth") == int(emulator)
