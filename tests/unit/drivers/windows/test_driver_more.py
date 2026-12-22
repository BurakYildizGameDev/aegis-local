"""WindowsDriver birim testleri."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import psutil
import pytest

from aegis.core.clock import FakeClock
from aegis.core.config import RunConfig
from aegis.core.errors import DriverError, DriverTimeout, InstallFailed
from aegis.core.models import (
    Action,
    ActionType,
    Bounds,
    Capability,
    DeviceEvent,
    DeviceEventType,
    NetworkMode,
    NetworkSpec,
    Platform,
    ResetLevel,
    TargetSpec,
)
from aegis.drivers.windows import driver as driver_mod
from aegis.drivers.windows.environment import WindowsEnvironment
from aegis.drivers.windows.eventlog import WinEvent
from aegis.drivers.windows.process import LaunchPlan
from aegis.drivers.windows.types import RawNode, RawTree, WindowInfo


def _fake_env() -> WindowsEnvironment:
    return WindowsEnvironment(
        build=26100,
        version_name="Windows 11",
        edition="Pro",
        installation_type="Client",
        arch="x64",
        is_admin=False,
        sandbox_installed=False,
        wsb_available=False,
        hyperv_installed=False,
        smart_app_control="off",
        session="console",
        dpi=96,
    )


def _node(ct: int, **kwargs: Any) -> RawNode:
    return RawNode(control_type=ct, rect=kwargs.pop("rect", (10, 10, 100, 50)), **kwargs)


def _win(hwnd: int = 1, title: str = "Form", cls: str = "Form", proc: str = "app.exe") -> WindowInfo:
    return WindowInfo(hwnd, 11, proc, cls, title, (0, 0, 100, 100))


class FakeUiaClient:
    def __init__(self, trees: dict[int, RawTree] | list[RawTree] | None = None) -> None:
        self.trees = trees
        self.closed = False
        self.read_calls: list[int] = []

    def read_window(self, hwnd: int, *, max_depth: int, max_elements: int) -> RawTree:
        del max_depth, max_elements
        self.read_calls.append(hwnd)
        if isinstance(self.trees, list):
            return self.trees.pop(0)
        assert isinstance(self.trees, dict)
        return self.trees[hwnd]

    def close(self) -> None:
        self.closed = True


class FakeProc:
    def __init__(
        self,
        *,
        pids: set[int] | None = None,
        windows: list[WindowInfo] | None = None,
        plan: LaunchPlan | None = None,
        exit_value: int | None = None,
        popen_pid: int | None = 11,
    ) -> None:
        self._pids = {11} if pids is None else pids
        self._windows = [] if windows is None else windows
        self.plan = plan or LaunchPlan("portable", Path("."), "app.exe", Path("app.exe"), None, "app", None)
        self._exit = exit_value
        self._popen = SimpleNamespace(pid=popen_pid) if popen_pid is not None else None
        self.killed = self.reinstalled = self.removed_copy = 0
        self.cleared_paths: list[Path] = []
        self.launched_args: list[tuple[str, ...]] = []
        self.wait_result: WindowInfo | None = self._windows[0] if self._windows else _win()

    def pids(self) -> set[int]:
        return set(self._pids)

    def windows(self) -> list[WindowInfo]:
        return list(self._windows)

    def launch(self, args: tuple[str, ...] = ()) -> int:
        self.launched_args.append(tuple(args))
        return 11

    def wait_window(self, timeout_s: float) -> WindowInfo | None:
        del timeout_s
        return self.wait_result

    def exit_code(self) -> int | None:
        return self._exit

    def alive(self) -> bool:
        return bool(self._pids)

    def kill(self) -> None:
        self.killed += 1

    def clear_data(self, paths: list[Path]) -> list[Path]:
        self.cleared_paths = list(paths)
        return list(paths)

    def reinstall(self) -> None:
        self.reinstalled += 1

    def remove_copy(self) -> None:
        self.removed_copy += 1


def test_preflight_non_windows_and_environment_branches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(driver_mod.win32, "IS_WINDOWS", False)
    monkeypatch.setattr(driver_mod.environment, "detect", _fake_env)
    drv = driver_mod.WindowsDriver(RunConfig(), FakeClock(), tmp_path, allow_unisolated=True)
    report = drv.preflight()
    assert report.blocked
    assert any(c.name == "windows" and not c.ok and c.severity == "blocker" for c in report.checks)

    monkeypatch.setattr(driver_mod.win32, "IS_WINDOWS", True)
    ok_report = drv.preflight()
    assert not ok_report.blocked
    assert any(c.name == "desktop" and c.severity == "warning" for c in ok_report.checks)
    assert any(c.name == "environment" and "Windows 11" in c.detail for c in ok_report.checks)

    def boom() -> WindowsEnvironment:
        raise RuntimeError("reg hata")

    monkeypatch.setattr(driver_mod.environment, "detect", boom)
    err_report = drv.preflight()
    assert not err_report.blocked
    assert any(c.name == "environment" and "okunamadı" in c.detail for c in err_report.checks)


@pytest.mark.parametrize(
    ("isolation", "allow_unisolated", "expected_hint"),
    [
        ("none", False, "--allow-unisolated"),
        ("sandbox", True, None),
        ("hyperv", True, None),
        ("remote", True, None),
    ],
)
def test_preflight_isolation_blockers(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    isolation: str,
    allow_unisolated: bool,
    expected_hint: str | None,
) -> None:
    monkeypatch.setattr(driver_mod.win32, "IS_WINDOWS", True)
    monkeypatch.setattr(driver_mod.environment, "detect", _fake_env)
    cfg = RunConfig.model_validate({"platform": {"windows": {"isolation": isolation}}})
    drv = driver_mod.WindowsDriver(cfg, FakeClock(), tmp_path, allow_unisolated=allow_unisolated)
    report = drv.preflight()
    assert report.blocked
    iso = [c for c in report.checks if c.name == "isolation" and not c.ok and c.severity == "blocker"]
    assert len(iso) == 1
    assert iso[0].fix_hint == expected_hint


def test_device_info_uses_environment_and_virtual_screen(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(driver_mod.environment, "detect", _fake_env)
    monkeypatch.setattr(driver_mod.win32, "virtual_screen", lambda: (0, 0, 1920, 1080))
    drv = driver_mod.WindowsDriver(RunConfig(), FakeClock(), tmp_path, allow_unisolated=True)
    info = drv.device_info()
    assert info.platform is Platform.WINDOWS
    assert info.device_id == "windows-local"
    assert info.api_level == 26100
    assert info.abi == "x64"
    assert (info.screen_width, info.screen_height) == (1920, 1080)
    assert info.is_emulator is False


def test_capabilities_for_portable_installed_and_aumid(tmp_path: Path) -> None:
    drv = driver_mod.WindowsDriver(
        RunConfig(), FakeClock(), tmp_path, allow_unisolated=True, allow_clear_data=False
    )
    drv.plan = LaunchPlan("portable", tmp_path, "a.exe", tmp_path / "a.exe", None, "a", None)
    assert drv.supports(Capability.RESET_REINSTALL, Capability.RESET_CLEAR_DATA)

    drv.plan = LaunchPlan("installed", tmp_path / "a.exe", None, tmp_path / "a.exe", None, "a", None)
    assert not drv.supports(Capability.RESET_REINSTALL)
    assert not drv.supports(Capability.RESET_CLEAR_DATA)

    drv_clear = driver_mod.WindowsDriver(
        RunConfig(), FakeClock(), tmp_path, allow_unisolated=True, allow_clear_data=True
    )
    drv_clear.plan = drv.plan
    assert drv_clear.supports(Capability.RESET_CLEAR_DATA)
    assert not drv_clear.supports(Capability.RESET_REINSTALL)

    drv_clear.plan = LaunchPlan("aumid", tmp_path, None, None, "Pkg_1!App", "Pkg", "Pkg_1")
    assert not drv_clear.supports(Capability.RESET_CLEAR_DATA)
    assert drv.supports(Capability.CRASH_EVENTS, Capability.EXIT_REASON)


def test_w5_launch_plan_enables_reset_capabilities_before_setup(tmp_path: Path) -> None:
    portable_exe = tmp_path / "a.exe"
    portable_plan = LaunchPlan("portable", tmp_path, "a.exe", portable_exe, None, "a", None)
    drv_portable = driver_mod.WindowsDriver(
        RunConfig(), FakeClock(), tmp_path, allow_unisolated=True, launch_plan=portable_plan
    )
    assert drv_portable.target_exe == portable_exe
    assert drv_portable.supports(Capability.RESET_CLEAR_DATA, Capability.RESET_REINSTALL)

    installed_plan = LaunchPlan("installed", portable_exe, None, portable_exe, None, "a", None)
    drv_installed = driver_mod.WindowsDriver(
        RunConfig(),
        FakeClock(),
        tmp_path,
        allow_unisolated=True,
        allow_clear_data=False,
        launch_plan=installed_plan,
    )
    assert not drv_installed.supports(Capability.RESET_CLEAR_DATA)
    assert not drv_installed.supports(Capability.RESET_REINSTALL)

    drv_installed_clear = driver_mod.WindowsDriver(
        RunConfig(),
        FakeClock(),
        tmp_path,
        allow_unisolated=True,
        allow_clear_data=True,
        launch_plan=installed_plan,
    )
    assert drv_installed_clear.supports(Capability.RESET_CLEAR_DATA)
    assert not drv_installed_clear.supports(Capability.RESET_REINSTALL)

    aumid_plan = LaunchPlan("aumid", tmp_path, None, None, "Pkg_1!App", "Pkg", "Pkg_1")
    drv_aumid = driver_mod.WindowsDriver(
        RunConfig(), FakeClock(), tmp_path, allow_unisolated=True, launch_plan=aumid_plan
    )
    assert drv_aumid.target_exe is None
    assert not drv_aumid.supports(Capability.RESET_CLEAR_DATA)
    assert not drv_aumid.supports(Capability.RESET_REINSTALL)


def test_setup_rejects_network_preexisting_and_succeeds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app_dir = tmp_path / "app"
    app_dir.mkdir()
    (app_dir / "demo.exe").touch()
    target = TargetSpec(artifact_path=app_dir, platform=Platform.WINDOWS)

    drv = driver_mod.WindowsDriver(
        RunConfig(),
        FakeClock(),
        tmp_path / "run",
        allow_unisolated=True,
        uia_factory=lambda timeout: FakeUiaClient(),  # type: ignore[arg-type,return-value]
    )
    net = NetworkSpec(mode=NetworkMode.LOCAL_CAPTURE, proxy_host="127.0.0.1", proxy_port=8080)
    with pytest.raises(DriverError, match="ağ"):
        drv.setup(target, net)

    monkeypatch.setattr(driver_mod.win32, "IS_WINDOWS", False)
    monkeypatch.setattr(driver_mod.win32, "set_dpi_awareness", lambda: True)
    monkeypatch.setattr(driver_mod.AppProcess, "preexisting", lambda self: [4242])
    with pytest.raises(InstallFailed, match="4242"):
        drv.setup(target, None)
    assert drv._can_manage_process is False

    monkeypatch.setattr(driver_mod.AppProcess, "preexisting", lambda self: [])
    info = drv.setup(target, None)
    assert drv._can_manage_process is True
    assert info.app_id == "demo"
    assert info.launcher_entry == "demo.exe"
    assert drv.performer is not None
    assert (tmp_path / "run" / "work" / "app" / "demo.exe").is_file()

    # AUMID planı exe olmadan da AppInfo üretir.
    pkg_dir = tmp_path / "pkg"
    pkg_dir.mkdir()
    aumid_target = TargetSpec(artifact_path=pkg_dir, platform=Platform.WINDOWS, app_id="MyPkg_1!App")
    cfg = RunConfig.model_validate({"platform": {"windows": {"launch": "aumid"}}})
    drv_uwp = driver_mod.WindowsDriver(
        cfg,
        FakeClock(),
        tmp_path / "run2",
        allow_unisolated=True,
        uia_factory=lambda timeout: FakeUiaClient(),  # type: ignore[arg-type,return-value]
    )
    uwp_info = drv_uwp.setup(aumid_target, None)
    assert uwp_info.app_id == "MyPkg_1!App"
    assert uwp_info.launcher_entry == "MyPkg"


def test_launch_errors_uipi_and_success(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    drv = driver_mod.WindowsDriver(RunConfig(), FakeClock(), tmp_path, allow_unisolated=True)
    with pytest.raises(DriverError, match="kurulmamış"):
        drv.launch()

    win = _win(hwnd=10)
    proc = FakeProc(windows=[win])
    drv.proc = proc  # type: ignore[assignment]
    drv.target = TargetSpec(artifact_path=tmp_path, platform=Platform.WINDOWS, launch_args=("--test",))

    proc.wait_result = None
    with pytest.raises(DriverError, match="30 saniye"):
        drv.launch()

    # (W9b, muCommander) Başlatıcı 0 ile çıkmış, devrettiği JVM yaşıyor: "çıktı" değil, gecikme.
    proc._exit = 0
    with pytest.raises(DriverError, match="30 saniye"):
        drv.launch()
    proc._pids = set()
    with pytest.raises(DriverError, match="pencere açmadan çıktı"):
        drv.launch()
    proc._exit, proc._pids = None, {11}

    proc.wait_result = win
    monkeypatch.setattr(driver_mod.win32, "process_elevated", lambda pid: True)
    monkeypatch.setattr(driver_mod.win32, "self_elevated", lambda: False)
    with pytest.raises(DriverError, match="UIPI"):
        drv.launch()

    activated: list[int] = []
    monkeypatch.setattr(driver_mod.win32, "self_elevated", lambda: True)
    monkeypatch.setattr(driver_mod.win32, "activate", lambda hwnd: activated.append(hwnd) or True)
    drv._death_reported = True
    drv.launch()
    assert drv._death_reported is False
    assert proc.launched_args[-1] == ("--test",)
    assert activated == [10]
    assert drv.drain_notices() == []

    # İlk iki deneme başarısız, üçüncüde başarılı olursa bildirim yazılmaz.
    attempts = {"n": 0}

    def flaky_activate(hwnd: int) -> bool:
        attempts["n"] += 1
        activated.append(hwnd)
        return attempts["n"] >= 3

    monkeypatch.setattr(driver_mod.win32, "activate", flaky_activate)
    drv.launch()
    assert attempts["n"] == 3
    assert drv.drain_notices() == []

    # 3 sn boyunca öne getirilemezse DriverError değil, activate_failed bildirimi yazılır.
    always_false_calls: list[int] = []
    monkeypatch.setattr(driver_mod.win32, "activate", lambda hwnd: always_false_calls.append(hwnd) or False)
    drv.launch()
    assert len(always_false_calls) >= 10
    assert drv.drain_notices() == [{"name": "activate_failed"}]


def test_get_screen_target_partial_notice_dedup_and_file_dialog(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    main_win = WindowInfo(1, 11, "app.exe", "Form", "Main", (0, 0, 400, 300))
    dlg_win = WindowInfo(2, 11, "app.exe", "#32770", "Aç", (0, 0, 300, 200))

    btn = _node(50000, automation_id="btnOk", name="Tamam", patterns=frozenset({"invoke"}))
    root = RawNode(control_type=50032, automation_id="frmMain", rect=(0, 0, 400, 300), children=(btn,))
    main_tree = RawTree(root=root, partial_reason="max_elements")
    full_tree = RawTree(root=root, partial_reason=None)
    dlg_tree = RawTree(
        root=_node(50032, rect=(0, 0, 300, 200), children=(_node(50004, automation_id="1148"),))
    )

    uia = FakeUiaClient([dlg_tree, main_tree, main_tree, full_tree, main_tree])
    proc = FakeProc(windows=[main_win])
    fg = {"hwnd": 2}
    sent_keys: list[Any] = []

    monkeypatch.setattr(driver_mod.win32, "foreground_window", lambda: fg["hwnd"])
    monkeypatch.setattr(
        driver_mod.win32, "window_info", lambda h: dlg_win if h == 2 else main_win if h == 1 else None
    )
    monkeypatch.setattr(
        driver_mod.win32, "send_key_events", lambda evs: (sent_keys.extend(evs), fg.update(hwnd=1))
    )

    drv = driver_mod.WindowsDriver(RunConfig(), FakeClock(start=5.0), tmp_path, allow_unisolated=True)
    drv.proc = proc  # type: ignore[assignment]
    drv.uia = uia  # type: ignore[assignment]

    # Dosya diyaloğu iptal edilip ana pencereye geçilir, partial_reason bildirimi bir kez eklenir.
    s1 = drv.get_screen()
    assert s1.is_target_app
    assert s1.window_name == "frmMain"
    assert s1.screen_hash.startswith("s:")
    assert s1.tree_available is True
    assert len(sent_keys) == 2
    events = drv.drain_events()
    assert len(events) == 1
    assert events[0].type is DeviceEventType.SYSTEM_DIALOG
    assert events[0].metadata["dialog"] == "file_dialog"
    assert events[0].metadata["other_app"] is False
    assert drv.drain_notices() == [{"name": "ui_tree_partial", "reason": "max_elements"}]

    # Aynı partial_reason tekrarlanmaz; temiz ağaç sonrasında tekrar partial olursa yeniden bildirilir.
    drv.get_screen()
    assert drv.drain_notices() == []
    drv.get_screen()
    assert drv.drain_notices() == []
    drv.get_screen()
    assert drv.drain_notices() == [{"name": "ui_tree_partial", "reason": "max_elements"}]

    # Alt öğe hatası (skipped_children > 0) skipped ve nodes_read alanlarıyla bildirilir.
    skipped_tree = RawTree(root=root, partial_reason=None, nodes_read=5, skipped_children=2)
    drv.uia = FakeUiaClient({1: skipped_tree})  # type: ignore[assignment]
    drv.get_screen()
    assert drv.drain_notices() == [
        {"name": "ui_tree_partial", "reason": "child_error", "skipped": 2, "nodes_read": 5}
    ]


def test_get_screen_foreign_window_dedup_and_no_foreground(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    foreign = WindowInfo(7, 99, "smartscreen.exe", "Frame", "SmartScreen", (0, 0, 100, 100))
    monkeypatch.setattr(driver_mod.win32, "foreground_window", lambda: 7)
    monkeypatch.setattr(driver_mod.win32, "window_info", lambda h: foreign if h == 7 else None)

    uia = FakeUiaClient({})
    drv = driver_mod.WindowsDriver(RunConfig(), FakeClock(), tmp_path, allow_unisolated=True)
    drv.proc = FakeProc(windows=[])  # type: ignore[assignment]
    drv.uia = uia  # type: ignore[assignment]

    s1 = drv.get_screen()
    s2 = drv.get_screen()
    assert s1.screen_hash == "s:foreign"
    assert s2.screen_hash == "s:foreign"
    assert uia.read_calls == []
    events = drv.drain_events()
    assert len(events) == 1
    assert events[0].metadata["dialog"] == "smartscreen"
    assert events[0].metadata["other_app"] is False

    # Ön plan penceresi yoksa boş foreign ekran döner.
    monkeypatch.setattr(driver_mod.win32, "foreground_window", lambda: 0)
    s3 = drv.get_screen()
    assert s3.foreground_app == ""
    assert s3.window_name == ""
    assert not s3.is_target_app


def test_capture_screenshot_marks_secure_window(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    win = _win(title="SecretForm")
    monkeypatch.setattr(driver_mod.win32, "foreground_window", lambda: 0)
    monkeypatch.setattr(driver_mod.win32, "window_info", lambda h: None)
    monkeypatch.setattr(driver_mod.screenshot, "capture_window", lambda hwnd, dest: (dest, True))

    drv = driver_mod.WindowsDriver(RunConfig(), FakeClock(), tmp_path, allow_unisolated=True)
    drv.proc = FakeProc(windows=[])  # type: ignore[assignment]
    # Hedef penceresi yok: hata değil, yer tutucu (yabancı pencere yakalanmaz).
    assert drv.capture_screenshot(tmp_path / "shot.png").read_bytes().startswith(b"\x89PNG")

    drv.proc = FakeProc(windows=[win])  # type: ignore[assignment]
    out = drv.capture_screenshot(tmp_path / "shot.png")
    assert out == tmp_path / "shot.png"
    assert "SecretForm" in drv._secure_windows

    # Sonraki get_screen aynı pencere adı için secure_window=True döndürür.
    monkeypatch.setattr(driver_mod.win32, "foreground_window", lambda: 1)
    monkeypatch.setattr(driver_mod.win32, "window_info", lambda h: win)
    secret_tree = RawTree(root=_node(50032, name="SecretForm", rect=(0, 0, 100, 100)))
    drv.uia = FakeUiaClient({1: secret_tree})  # type: ignore[assignment]
    screen = drv.get_screen()
    assert screen.secure_window is True

    # Siyah olmayan ekran görüntüsü _secure_windows'a eklenmez.
    monkeypatch.setattr(driver_mod.screenshot, "capture_window", lambda hwnd, dest: (dest, False))
    monkeypatch.setattr(driver_mod.win32, "window_info", lambda h: _win(title="NormalForm"))
    drv._last_screen = screen.model_copy(update={"window_name": "NormalForm"})
    drv.capture_screenshot(tmp_path / "ok.png")
    assert "NormalForm" not in drv._secure_windows


def test_collect_telemetry_cpu_first_none_and_second_computed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tick = {"n": 1}

    class FakePsProcess:
        def __init__(self, pid: int) -> None:
            if pid == 99:
                raise psutil.NoSuchProcess(pid)

        def memory_info(self) -> Any:
            return SimpleNamespace(private=2048 * 1024, rss=4096 * 1024)

        def num_threads(self) -> int:
            return 3

        def cpu_times(self) -> tuple[float, float]:
            return (1.0, 0.5) if tick["n"] == 1 else (2.0, 1.5)

    perf = iter([10.0, 12.0])
    win = _win()
    monkeypatch.setattr(driver_mod.psutil, "Process", FakePsProcess)
    monkeypatch.setattr(driver_mod.time, "perf_counter", lambda: next(perf))
    monkeypatch.setattr(driver_mod.win32, "foreground_window", lambda: 1)
    monkeypatch.setattr(driver_mod.win32, "window_info", lambda h: win)
    monkeypatch.setattr(driver_mod.win32, "gui_resources", lambda pid: (5, 7))

    drv = driver_mod.WindowsDriver(RunConfig(), FakeClock(start=1.0), tmp_path, allow_unisolated=True)
    drv.proc = FakeProc(pids={11, 99}, popen_pid=11)  # type: ignore[assignment]

    first = drv.collect_telemetry()
    assert first.process_alive is True
    assert first.pid == 11
    assert first.in_foreground is True
    assert first.cpu_percent is None
    assert first.memory_kb == 2048
    assert first.metrics == {
        "rss_kb": 4096.0,
        "threads": 3.0,
        "processes": 1.0,
        "handles": 0.0,
        "gdi_objects": 5.0,
        "user_objects": 7.0,
    }

    tick["n"] = 2
    second = drv.collect_telemetry()
    assert second.cpu_percent == pytest.approx(100.0)


def test_drain_events_expired_back_close_sorting_and_closing_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    drv = driver_mod.WindowsDriver(RunConfig(), FakeClock(start=20.0), tmp_path, allow_unisolated=True)
    drv.proc = FakeProc(pids=set(), exit_value=0, popen_pid=77)  # type: ignore[assignment]

    # Süresi geçmiş back kapanışı (5 sn üstü) temiz çıkış (EXIT_INFO) olarak raporlanır.
    monkeypatch.setattr(driver_mod.time, "monotonic", lambda: 100.0)
    drv._closed_by_back = 90.0
    drv._events.append(DeviceEvent(type=DeviceEventType.SYSTEM_DIALOG, timestamp=5.0, summary="early"))
    events = drv.drain_events()
    assert [e.type for e in events] == [DeviceEventType.SYSTEM_DIALOG, DeviceEventType.EXIT_INFO]
    assert events[1].metadata["exit_code_hex"] == "0x00000000"
    assert events[1].metadata["exit_kind"] == "clean"
    assert drv.drain_events() == []

    # 5 sn içinde exit_code == 0 ise olay yerine app_closed_by_back bildirimi üretilir.
    now = {"t": 200.0}
    monkeypatch.setattr(driver_mod.time, "monotonic", lambda: now["t"])
    drv._death_reported = False
    drv._note_back_close()
    now["t"] = 202.0
    assert drv.drain_events() == []
    assert drv.drain_notices() == [{"name": "app_closed_by_back", "exit_code": 0}]

    # (W9) 5 sn içinde uygulamanın kendi seçtiği sıfır olmayan kod da beklenen kapanıştır.
    drv._death_reported = False
    drv._note_back_close()
    drv.proc = FakeProc(pids=set(), exit_value=2, popen_pid=77)  # type: ignore[assignment]
    now["t"] = 201.0
    assert drv.drain_events() == []
    assert drv.drain_notices() == [{"name": "app_closed_by_back", "exit_code": 2}]

    # 5 sn içinde bile NTSTATUS çökme kodu çökmedir.
    drv._death_reported = False
    drv._note_back_close()
    drv.proc = FakeProc(pids=set(), exit_value=0xC0000005, popen_pid=77)  # type: ignore[assignment]
    crashed = drv.drain_events()
    assert DeviceEventType.CRASH_NATIVE in [e.type for e in crashed]

    # _closing True iken çıkış olayı eklenmez.
    drv._death_reported = False
    drv._closing = True
    assert drv.drain_events() == []


def test_reset_levels_perform_reconnect_and_teardown(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    uia_instances: list[FakeUiaClient] = []

    def make_uia(timeout: int) -> FakeUiaClient:
        del timeout
        inst = FakeUiaClient()
        uia_instances.append(inst)
        return inst

    drv = driver_mod.WindowsDriver(
        RunConfig(),
        FakeClock(),
        tmp_path,
        allow_unisolated=True,
        uia_factory=make_uia,  # type: ignore[arg-type]
    )
    with pytest.raises(DriverError, match="kurulmamış"):
        drv.perform(Action(action_id="a", type=ActionType.WAIT, origin="explorer"))

    proc = FakeProc(pids={11}, windows=[_win()])
    drv.proc = proc  # type: ignore[assignment]
    drv.plan = LaunchPlan("installed", tmp_path / "a.exe", None, tmp_path / "a.exe", None, "demo", None)
    drv.uia = make_uia(3000)  # type: ignore[assignment]
    drv._can_manage_process = True

    with pytest.raises(DriverError, match="anlık görüntü"):
        drv.reset_app_state(ResetLevel.SNAPSHOT)
    with pytest.raises(DriverError, match="CLEAR_DATA"):
        drv.reset_app_state(ResetLevel.CLEAR_DATA)
    with pytest.raises(DriverError, match="REINSTALL"):
        drv.reset_app_state(ResetLevel.REINSTALL)

    launched: list[str] = []
    monkeypatch.setattr(drv, "launch", lambda: launched.append("go"))
    drv.reset_app_state(ResetLevel.RESTART)
    assert proc.killed == 1
    assert launched == ["go"]

    # Portable plan ile CLEAR_DATA ve REINSTALL çalışır.
    portable = LaunchPlan("portable", tmp_path, "demo.exe", tmp_path / "demo.exe", None, "demo", None)
    drv.plan = portable
    proc.plan = portable
    monkeypatch.setenv("APPDATA", r"C:\Users\u\AppData\Roaming")
    monkeypatch.setenv("LOCALAPPDATA", r"C:\Users\u\AppData\Local")
    drv.reset_app_state(ResetLevel.CLEAR_DATA)
    assert len(proc.cleared_paths) == 2
    assert drv.drain_notices()[0]["name"] == "data_cleared"
    drv.reset_app_state(ResetLevel.REINSTALL)
    assert proc.reinstalled == 1

    # reconnect eski UIA'yı kapatıp yenisini ve performer'ı kurar.
    monkeypatch.setattr(driver_mod.win32, "foreground_window", lambda: 0)
    monkeypatch.setattr(driver_mod.win32, "window_info", lambda h: None)
    assert drv.reconnect() is True
    assert uia_instances[0].closed is True
    assert drv.performer is not None
    assert drv.perform(Action(action_id="w1", type=ActionType.WAIT, params={"ms": 10}, origin="explorer")).ok

    # teardown süreci öldürür, kopyayı siler, kalan pencere/pid varsa bildirim yazar ve idempotenttir.
    drv.teardown()
    assert proc.killed == 3
    assert proc.removed_copy == 1
    assert uia_instances[1].closed is True
    assert drv.drain_notices() == [{"name": "teardown_incomplete"}]
    drv.teardown()
    assert proc.killed == 3

    # _can_manage_process False iken teardown mevcut kullanıcı sürecini öldürmez.
    drv_unmanaged = driver_mod.WindowsDriver(RunConfig(), FakeClock(), tmp_path, allow_unisolated=True)
    existing_proc = FakeProc(pids={55}, windows=[])
    drv_unmanaged.proc = existing_proc  # type: ignore[assignment]
    drv_unmanaged._can_manage_process = False
    drv_unmanaged.teardown()
    assert existing_proc.killed == 0

    # setup öncesi teardown güvenlidir ve idempotenttir.
    fresh = driver_mod.WindowsDriver(RunConfig(), FakeClock(), tmp_path, allow_unisolated=True)
    fresh.teardown()
    fresh.teardown()
    assert fresh._torn_down is True


def test_driver_edge_branches_telemetry_empty_and_clean_teardown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    win = _win(hwnd=1)
    drv = driver_mod.WindowsDriver(
        RunConfig(),
        FakeClock(start=3.0),
        tmp_path,
        allow_unisolated=True,
        uia_factory=lambda timeout: FakeUiaClient(),  # type: ignore[arg-type,return-value]
    )
    drv.proc = FakeProc(pids={11}, windows=[win])  # type: ignore[assignment]

    # uia kurulmadan hedef pencere okunmak istenirse DriverError fırlatılır.
    monkeypatch.setattr(driver_mod.win32, "foreground_window", lambda: 1)
    monkeypatch.setattr(driver_mod.win32, "window_info", lambda h: win if h == 1 else None)
    with pytest.raises(DriverError, match="UI Automation"):
        drv.get_screen()

    # Etkileşimsiz öğeler (etiket/metin) screen_hash hesabında atlanır; _ensure_foreground yedek yolu.
    lbl = _node(50020, automation_id="lblInfo", name="Bilgi")
    root = _node(50032, automation_id="frm", rect=(0, 0, 100, 100), children=(lbl,))
    drv.uia = FakeUiaClient({1: RawTree(root=root)})  # type: ignore[assignment]
    scr = drv.get_screen()
    assert scr.is_target_app
    assert len(scr.elements) == 1

    fg = {"hwnd": 0}
    activated: list[int] = []
    monkeypatch.setattr(driver_mod.win32, "foreground_window", lambda: fg["hwnd"])
    monkeypatch.setattr(
        driver_mod.win32,
        "activate",
        lambda h: (activated.append(h), fg.update(hwnd=h), True)[-1],
    )
    assert drv._ensure_foreground() is True
    assert activated == [1]

    # Ölü süreçte collect_telemetry process_alive=False, pid=None döndürür; exit_code None ise olay yok.
    drv.proc = FakeProc(pids=set(), windows=[], exit_value=None, popen_pid=None)  # type: ignore[assignment]
    snap = drv.collect_telemetry()
    assert snap.process_alive is False
    assert snap.pid is None
    assert snap.in_foreground is False
    assert drv.drain_events() == []

    # Temiz teardown eksik süreç/pencere bildirimi üretmez.
    drv._can_manage_process = True
    drv.teardown()
    assert drv.drain_notices() == []


def test_preflight_warns_on_rdp_and_blocks_locked_screen(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(driver_mod.win32, "IS_WINDOWS", True)
    drv = driver_mod.WindowsDriver(RunConfig(), FakeClock(), tmp_path, allow_unisolated=True)

    rdp_env = WindowsEnvironment(**{**_fake_env().model_dump(), "session": "rdp", "screen_locked": False})
    monkeypatch.setattr(driver_mod.environment, "detect", lambda: rdp_env)
    rdp_report = drv.preflight()
    assert rdp_report.blocked is False
    session_warnings = [c for c in rdp_report.checks if c.name == "session" and c.severity == "warning"]
    assert len(session_warnings) == 1
    assert "RDP" in session_warnings[0].detail

    locked_env = WindowsEnvironment(
        **{**_fake_env().model_dump(), "session": "console", "screen_locked": True}
    )
    monkeypatch.setattr(driver_mod.environment, "detect", lambda: locked_env)
    locked_report = drv.preflight()
    assert locked_report.blocked is True
    lock_blockers = [
        c for c in locked_report.checks if c.name == "screen_lock" and not c.ok and c.severity == "blocker"
    ]
    assert len(lock_blockers) == 1


class _FakeEventLogReader:
    def __init__(self, batches: list[list[WinEvent]] | None = None, *, fail_init: bool = False) -> None:
        self.batches = list(batches or [])
        self.fail_init = fail_init
        self.initialized = False
        self.poll_calls = 0

    def initialize(self) -> int:
        if self.fail_init:
            raise RuntimeError("wevtutil erişim hatası")
        self.initialized = True
        return 100

    def poll(self, *, exe_names: Any = (), pids: Any = ()) -> list[WinEvent]:
        del exe_names, pids
        self.poll_calls += 1
        return self.batches.pop(0) if self.batches else []


def test_w5_crash_events_managed_native_timeout_and_startup_crash(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app_dir = tmp_path / "app"
    app_dir.mkdir()
    (app_dir / "demo.exe").touch()
    target = TargetSpec(artifact_path=app_dir, platform=Platform.WINDOWS)
    monkeypatch.setattr(driver_mod.win32, "IS_WINDOWS", False)
    monkeypatch.setattr(driver_mod.win32, "set_dpi_awareness", lambda: True)
    monkeypatch.setattr(driver_mod.AppProcess, "preexisting", lambda self: [])
    monkeypatch.setattr(driver_mod.AppProcess, "windows", lambda self: [])

    # 1. EventLog 1026 + CLR_EXCEPTION -> EXIT_INFO + tek CRASH_MANAGED
    ev_1026 = WinEvent(
        record_id=201,
        event_id=1026,
        provider=".NET Runtime",
        time="2026-12-16T00:00:00Z",
        app_name="demo.exe",
        pid=11,
        text="Application: demo.exe\nException Info: System.ArgumentException: title too long\n",
    )
    reader1 = _FakeEventLogReader([[], [ev_1026]])
    drv = driver_mod.WindowsDriver(
        RunConfig(),
        FakeClock(start=10.0),
        tmp_path / "r1",
        allow_unisolated=True,
        uia_factory=lambda t: FakeUiaClient(),  # type: ignore[arg-type,return-value]
        eventlog_factory=lambda: reader1,  # type: ignore[arg-type,return-value]
        eventlog_wait_s=2.0,
    )
    drv.setup(target, None)
    assert reader1.initialized is True
    drv.proc = FakeProc(pids=set(), windows=[], exit_value=-532462766, popen_pid=11)  # type: ignore[assignment]
    events = drv.drain_events()
    assert [e.type for e in events] == [DeviceEventType.EXIT_INFO, DeviceEventType.CRASH_MANAGED]
    assert events[0].metadata["exit_code_hex"] == "0xE0434352"
    assert events[1].metadata["source"] == "eventlog"
    assert events[1].metadata["stack_format"] == "dotnet"
    assert events[1].metadata["exception"] == "System.ArgumentException"
    assert "title too long" in events[1].raw
    assert drv.drain_events() == []  # aynı ölüm tekrar üretilmez

    # 2. EventLog 1000 gelmezse 10 sn bekleme sonunda çıkış koduyla CRASH_NATIVE üretilir.
    reader_empty = _FakeEventLogReader([])
    drv2 = driver_mod.WindowsDriver(
        RunConfig(),
        FakeClock(start=50.0),
        tmp_path / "r2",
        allow_unisolated=True,
        uia_factory=lambda t: FakeUiaClient(),  # type: ignore[arg-type,return-value]
        eventlog_factory=lambda: reader_empty,  # type: ignore[arg-type,return-value]
        eventlog_wait_s=0.5,
    )
    drv2.setup(target, None)
    drv2.proc = FakeProc(pids=set(), windows=[], exit_value=0xC0000005, popen_pid=22)  # type: ignore[assignment]
    native_events = drv2.drain_events()
    assert [e.type for e in native_events] == [DeviceEventType.EXIT_INFO, DeviceEventType.CRASH_NATIVE]
    assert native_events[1].metadata["source"] == "exit_code"
    assert native_events[1].metadata["signal"] == "STATUS_ACCESS_VIOLATION"

    # 3. EventLog 1000 varsa signal AD|modül (ofsetsiz) olur; ofset metadata ve raw'da kalır.
    ev_1000 = WinEvent(
        record_id=301,
        event_id=1000,
        provider="Application Error",
        time="2026-12-16T00:00:00Z",
        app_name="demo.exe",
        module="demo.exe",
        offset="00001825",
        exception_code="0xC0000409",
        pid=33,
        text="demo.exe+00001825 (0xC0000409)",
    )
    reader3 = _FakeEventLogReader([[ev_1000]])
    drv3 = driver_mod.WindowsDriver(
        RunConfig(),
        FakeClock(start=60.0),
        tmp_path / "r3",
        allow_unisolated=True,
        uia_factory=lambda t: FakeUiaClient(),  # type: ignore[arg-type,return-value]
        eventlog_factory=lambda: reader3,  # type: ignore[arg-type,return-value]
    )
    drv3.setup(target, None)
    drv3.proc = FakeProc(pids=set(), windows=[], exit_value=0xC0000409, popen_pid=33)  # type: ignore[assignment]
    ev3 = drv3.drain_events()
    assert ev3[1].type is DeviceEventType.CRASH_NATIVE
    assert ev3[1].metadata["signal"] == "STATUS_STACK_BUFFER_OVERRUN|demo.exe"
    assert ev3[1].metadata["offset"] == "00001825"
    assert "00001825" in ev3[1].raw
    assert ev3[1].metadata["event_record_id"] == 301

    # 4. launch() sırasında açılışta çökme (CLR/native/abort) DriverError fırlatmaz (WT12).
    crash_proc = FakeProc(pids=set(), windows=[], exit_value=-532462766, popen_pid=44)
    crash_proc.wait_result = None
    drv2.proc = crash_proc  # type: ignore[assignment]
    drv2.launch()  # DriverError fırlatmamalı

    # 5. launch() sırasında unknown çıkış kodu yine DriverError fırlatır.
    unknown_proc = FakeProc(pids=set(), windows=[], exit_value=1, popen_pid=45)
    unknown_proc.wait_result = None
    drv2.proc = unknown_proc  # type: ignore[assignment]
    with pytest.raises(DriverError, match="0x00000001"):
        drv2.launch()

    # 6. EventLogReader initialize() hatası setup'ı durdurmaz, teknik bildirim yazar.
    drv_fail = driver_mod.WindowsDriver(
        RunConfig(),
        FakeClock(),
        tmp_path / "r4",
        allow_unisolated=True,
        uia_factory=lambda t: FakeUiaClient(),  # type: ignore[arg-type,return-value]
        eventlog_factory=lambda: _FakeEventLogReader(fail_init=True),  # type: ignore[arg-type,return-value]
    )
    drv_fail.setup(target, None)
    assert any(n["name"] == "eventlog_init_failed" for n in drv_fail.drain_notices())


def test_w5_hang_detection_duration_dedup_and_uia_timeout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = FakeClock(start=100.0)
    win = _win(hwnd=77, title="MainForm")
    hung_state: dict[str, Any] = {"hung": False, "responsive": False, "timeouts": []}

    monkeypatch.setattr(driver_mod.win32, "IS_WINDOWS", True)
    monkeypatch.setattr(driver_mod.win32, "foreground_window", lambda: 77)
    monkeypatch.setattr(driver_mod.win32, "window_info", lambda hwnd: win if hwnd == 77 else None)
    monkeypatch.setattr(driver_mod.win32, "is_hung", lambda hwnd: hung_state["hung"])

    def fake_smt(hwnd: int, timeout_ms: int = 5000) -> bool:
        del hwnd
        hung_state["timeouts"].append(timeout_ms)
        return bool(hung_state["responsive"])

    monkeypatch.setattr(driver_mod.win32, "send_message_timeout_null", fake_smt)

    drv = driver_mod.WindowsDriver(RunConfig(), clock, tmp_path, allow_unisolated=True)
    drv.proc = FakeProc(pids={11}, windows=[win])  # type: ignore[assignment]
    drv._last_target_hwnd = 77
    drv._last_target_window_name = "mainForm"

    # < 5 sn yanıtsızlıkta (is_hung=False) ANR üretilmez.
    assert drv.drain_events() == []
    clock.sleep(3.0)
    assert drv.drain_events() == []

    # >= 5 sn olunca takılma bekleyen olur (W9b): olay düzelince süresiyle gelir.
    clock.sleep(2.5)
    assert drv.drain_events() == []

    # Donma sürerken olay üretilmez.
    clock.sleep(4.0)
    assert drv.drain_events() == []

    # Donma bitince tek ANR (düzeldi, ölçülen süre) üretilir ve sayaç sıfırlanır.
    clock.sleep(1.5)
    hung_state["hung"] = False
    hung_state["responsive"] = True
    anr_events = drv.drain_events()
    assert len(anr_events) == 1
    assert anr_events[0].type is DeviceEventType.ANR
    assert anr_events[0].metadata["duration_s"] == pytest.approx(11.0)
    assert anr_events[0].metadata["recovered"] is True
    assert anr_events[0].metadata["source"] == "win32_hung"
    assert anr_events[0].metadata["window_name"] == "mainForm"

    # UIA DriverTimeout sırasında UIA çağrısı yapmadan ANR tespit edilir.
    class TimeoutUia:
        def read_window(self, *args: Any, **kwargs: Any) -> RawTree:
            clock.sleep(3.0)
            raise DriverTimeout("UIA zaman aşımı")

    drv.uia = TimeoutUia()  # type: ignore[assignment]
    hung_state["hung"] = True
    hung_state["responsive"] = False
    with pytest.raises(DriverTimeout):
        drv.get_screen()
    assert drv.drain_events() == []  # takılma tespit edildi, sonucu bekleniyor
    clock.sleep(driver_mod.HANG_CONFIRM_S)
    timeout_anr = drv.drain_events()
    assert len(timeout_anr) == 1
    assert timeout_anr[0].metadata["recovered"] is False
    assert timeout_anr[0].type is DeviceEventType.ANR
    assert timeout_anr[0].metadata["duration_s"] >= 5.0
    assert all(t <= driver_mod.HANG_PROBE_TIMEOUT_MS for t in hung_state["timeouts"])


def test_w5_wer_guard_setup_and_teardown_lifecycle(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    app_dir = tmp_path / "app"
    app_dir.mkdir()
    (app_dir / "demo.exe").touch()
    target = TargetSpec(artifact_path=app_dir, platform=Platform.WINDOWS)
    monkeypatch.setattr(driver_mod.win32, "IS_WINDOWS", False)
    monkeypatch.setattr(driver_mod.win32, "set_dpi_awareness", lambda: True)
    monkeypatch.setattr(driver_mod.AppProcess, "preexisting", lambda self: [])
    monkeypatch.setattr(driver_mod.AppProcess, "windows", lambda self: [])

    events_called: list[str] = []

    class FakeGuard:
        def suppress_wer_ui(self) -> None:
            events_called.append("suppress")

        def configure_local_dumps(self, exe_name: str, dumps_dir: Path, *, is_admin: bool) -> dict[str, Any]:
            del dumps_dir
            events_called.append(f"dumps:{exe_name}:{is_admin}")
            return {"name": "wer_local_dumps_disabled", "reason": "not_admin"}

        def restore_all(self) -> list[str]:
            events_called.append("restore")
            return []

    drv = driver_mod.WindowsDriver(
        RunConfig(),
        FakeClock(),
        tmp_path / "run",
        allow_unisolated=True,
        uia_factory=lambda t: FakeUiaClient(),  # type: ignore[arg-type,return-value]
        wer_guard_factory=lambda p: FakeGuard(),  # type: ignore[arg-type,return-value]
    )
    drv.setup(target, None)
    assert events_called == ["suppress", "dumps:demo.exe:False"]
    assert any(n["name"] == "wer_local_dumps_disabled" for n in drv.drain_notices())
    drv.teardown()
    assert events_called == ["suppress", "dumps:demo.exe:False", "restore"]

    # setup() yarıda hata verirse WER guard geri yüklenir ve taşınabilir kopya temizlenir.
    events_called.clear()
    run_fail = tmp_path / "run_fail"
    drv_fail = driver_mod.WindowsDriver(
        RunConfig(),
        FakeClock(),
        run_fail,
        allow_unisolated=True,
        uia_factory=lambda t: (_ for _ in ()).throw(DriverError("uia init failed")),  # type: ignore[arg-type,return-value]
        wer_guard_factory=lambda p: FakeGuard(),  # type: ignore[arg-type,return-value]
    )
    with pytest.raises(DriverError, match="uia init failed"):
        drv_fail.setup(target, None)
    assert events_called == ["suppress", "dumps:demo.exe:False", "restore"]
    assert not (run_fail / "work" / "app").exists()


def test_w5_preflight_warns_when_exe_requires_admin(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    exe = tmp_path / "admin.exe"
    exe.touch()
    monkeypatch.setattr(driver_mod.win32, "IS_WINDOWS", True)
    monkeypatch.setattr(driver_mod.environment, "detect", _fake_env)
    monkeypatch.setattr(driver_mod.win32, "exe_requires_admin", lambda p: p == exe)

    drv = driver_mod.WindowsDriver(RunConfig(), FakeClock(), tmp_path, allow_unisolated=True, target_exe=exe)
    report = drv.preflight()
    assert not report.blocked
    uac_warnings = [c for c in report.checks if c.name == "uac" and c.severity == "warning"]
    assert len(uac_warnings) == 1
    assert "requireAdministrator" in uac_warnings[0].detail

    drv_normal = driver_mod.WindowsDriver(
        RunConfig(), FakeClock(), tmp_path, allow_unisolated=True, target_exe=tmp_path / "user.exe"
    )
    assert not any(c.name == "uac" for c in drv_normal.preflight().checks)


def test_get_screen_frame_only_window_is_blind_with_client_viewport(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """(W9, ADR 0047 §3) Yalnız çerçeve + boş bölme → kör mod; viewport istemci alanı (yoksa pencere)."""
    win = WindowInfo(1, 11, "app.exe", "SunAwtFrame", "Tuval", (100, 100, 500, 400))
    title = _node(50037, children=(_node(50000, automation_id="Close", patterns=frozenset({"invoke"})),))
    canvas = _node(50033, name="Tuval", rect=(110, 140, 490, 390))
    blank = RawTree(root=RawNode(control_type=50032, rect=(100, 100, 500, 400), children=(title, canvas)))
    monkeypatch.setattr(driver_mod.win32, "foreground_window", lambda: 1)
    monkeypatch.setattr(driver_mod.win32, "window_info", lambda h: win)
    monkeypatch.setattr(driver_mod.win32, "client_rect_screen", lambda h: (108, 131, 492, 392))
    drv = driver_mod.WindowsDriver(RunConfig(), FakeClock(start=5.0), tmp_path, allow_unisolated=True)
    drv.proc = FakeProc(windows=[win])  # type: ignore[assignment]
    drv.uia = FakeUiaClient({1: blank})  # type: ignore[assignment]
    shot = drv.get_screen()
    assert shot.is_target_app
    assert shot.tree_available is False
    assert all(e.attributes.get("automation_id") != "Close" for e in shot.elements)
    assert shot.viewport == Bounds(x1=108, y1=131, x2=492, y2=392)

    def no_client(h: int) -> None:
        raise DriverError("yok")

    monkeypatch.setattr(driver_mod.win32, "client_rect_screen", no_client)
    assert drv.get_screen().viewport == Bounds(x1=100, y1=100, x2=500, y2=400)


def test_app_chosen_exit_after_close_button_is_not_a_death(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """(W9) Kapat düğmesinden sonra uygulamanın kendi koduyla (ör. 2) çıkışı ölüm değil; çökme kodu çökme."""
    drv = driver_mod.WindowsDriver(RunConfig(), FakeClock(start=20.0), tmp_path, allow_unisolated=True)
    now = {"t": 300.0}
    monkeypatch.setattr(driver_mod.time, "monotonic", lambda: now["t"])

    drv.proc = FakeProc(pids=set(), exit_value=2, popen_pid=77)  # type: ignore[assignment]
    drv._closed_by_user = 299.0
    assert drv.drain_events() == []
    assert drv.drain_notices() == [{"name": "app_closed_by_user", "exit_code": 2}]

    # Çökme kodu (NTSTATUS) kapat düğmesinden sonra da çökmedir.
    drv._death_reported = False
    drv._closed_by_user = 299.0
    drv.proc = FakeProc(pids=set(), exit_value=0xC0000005, popen_pid=77)  # type: ignore[assignment]
    assert DeviceEventType.CRASH_NATIVE in [e.type for e in drv.drain_events()]

    # Süre geçtiyse (5 sn üstü) kendi kodlu çıkış yine PROCESS_DIED.
    drv._death_reported = False
    drv._closed_by_user = 290.0
    drv.proc = FakeProc(pids=set(), exit_value=2, popen_pid=77)  # type: ignore[assignment]
    assert DeviceEventType.PROCESS_DIED in [e.type for e in drv.drain_events()]


def test_identity_excluded_process_is_reported_once_and_app_counts_as_dead(tmp_path: Path) -> None:
    """(W9) Kökün pid'i başka sürece geçti: süreç hedef sayılmadığından uygulama ölü görünür ve sürücü
    dışlanan süreci bir kez `pid_identity_excluded` teknik olayıyla yazar."""
    drv = driver_mod.WindowsDriver(RunConfig(), FakeClock(), tmp_path, allow_unisolated=True)
    proc = FakeProc(pids=set(), exit_value=0xC000041D, popen_pid=77)
    proc.identity_excluded = {77: "svchost.exe"}  # type: ignore[attr-defined]
    drv.proc = proc  # type: ignore[assignment]
    events = drv.drain_events()
    assert DeviceEventType.CRASH_NATIVE in [e.type for e in events]
    assert drv.drain_notices() == [{"name": "pid_identity_excluded", "pid": 77, "image": "svchost.exe"}]
    drv.drain_events()
    assert drv.drain_notices() == []
    proc.identity_excluded[5] = "Runner.Listener.exe"  # type: ignore[attr-defined]
    drv.drain_events()
    assert drv.drain_notices() == [
        {"name": "pid_identity_excluded", "pid": 5, "image": "Runner.Listener.exe"}
    ]


@pytest.mark.parametrize(
    ("name", "kind", "marked"),
    [
        ("Close", ActionType.TAP, True),
        ("Save", ActionType.TAP, False),
        ("Close", ActionType.RAPID_TAP, True),  # (W9b) stresin hızlı dokunması
    ],
)
def test_perform_marks_close_intent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str, kind: ActionType, marked: bool
) -> None:
    from aegis.core.models import ActionResult, Locator, ScreenState

    drv = driver_mod.WindowsDriver(RunConfig(), FakeClock(), tmp_path, allow_unisolated=True)
    monkeypatch.setattr(driver_mod.time, "monotonic", lambda: 50.0)
    ok = ActionResult(action_id="A1", ok=True, started_at=0.0, ended_at=0.0)
    drv.performer = SimpleNamespace(perform=lambda action, screen: ok)  # type: ignore[assignment]
    drv._last_screen = ScreenState(
        screen_hash="s:1",
        abstraction_level=1,
        foreground_app="app.exe",
        window_name="Ana",
        is_target_app=True,
        elements=(),
        tree_available=True,
        captured_at=0.0,
    )
    target = Locator(
        content_desc=name, class_name="Button", structural_path="0/1", bounds=Bounds(x1=0, y1=0, x2=9, y2=9)
    )
    drv.perform(Action(action_id="A1", type=kind, target=target, origin="explorer"))
    assert (drv._closed_by_user == 50.0) is marked


def test_ui_thread_cpu_measured_on_window_owner_thread(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """(W9b) PERF-CPU-001 için UI iş parçacığı: süreç toplamı değil, pencerenin sahibi olan iş parçacığı."""
    spent = {"t": 1.0}

    class FakePsProcess:
        def __init__(self, pid: int) -> None:
            pass

        def threads(self) -> list[Any]:
            return [
                SimpleNamespace(id=7, user_time=spent["t"], system_time=0.0),
                SimpleNamespace(id=8, user_time=50.0, system_time=0.0),  # GC iş parçacığı
            ]

    monkeypatch.setattr(driver_mod.psutil, "Process", FakePsProcess)
    monkeypatch.setattr(driver_mod.win32, "window_thread_id", lambda hwnd: 7)
    drv = driver_mod.WindowsDriver(RunConfig(), FakeClock(start=1.0), tmp_path, allow_unisolated=True)
    win = _win()
    assert drv._ui_thread_cpu(win, {win.pid}, 10.0) is None  # ilk örnek
    spent["t"] = 2.5
    assert drv._ui_thread_cpu(win, {win.pid}, 12.0) == 75.0
    monkeypatch.setattr(driver_mod.win32, "window_thread_id", lambda hwnd: 9)  # başka iş parçacığı
    assert drv._ui_thread_cpu(win, {win.pid}, 14.0) is None


def test_ui_thread_cpu_absent_without_window_or_access(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Denied:
        def __init__(self, pid: int) -> None:
            pass

        def threads(self) -> list[Any]:
            raise psutil.AccessDenied(1)

    monkeypatch.setattr(driver_mod.psutil, "Process", Denied)
    monkeypatch.setattr(driver_mod.win32, "window_thread_id", lambda hwnd: 7)
    drv = driver_mod.WindowsDriver(RunConfig(), FakeClock(start=1.0), tmp_path, allow_unisolated=True)
    assert drv._ui_thread_cpu(None, set(), 1.0) is None
    assert drv._ui_thread_cpu(_win(), {_win().pid}, 1.0) is None
