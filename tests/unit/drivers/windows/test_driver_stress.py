"""WindowsDriver stres komutları, yetenekler, kill_background ve teardown birim testleri (W8)."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from aegis.core.clock import FakeClock
from aegis.core.config import RunConfig
from aegis.core.models import (
    Action,
    ActionType,
    Bounds,
    Capability,
    DeviceEventType,
    ElementType,
    EntryPoints,
    Locator,
    Platform,
    ScreenState,
    TargetSpec,
    UIElement,
)
from aegis.drivers.base import UNSUPPORTED
from aegis.drivers.windows import driver as driver_mod
from aegis.drivers.windows import input as input_mod
from aegis.drivers.windows.input import TARGET_IN_FOREGROUND, WinInputPerformer
from aegis.drivers.windows.process import LaunchPlan
from aegis.drivers.windows.stress_ops import StressRefused, StressTarget, WinStressOps
from aegis.drivers.windows.types import RawNode, RawTree, WindowInfo
from aegis.drivers.windows.wer import REG_DWORD, THEME_KEY, THEME_VALUE, Hive, WindowsRegistryGuard


def _win(hwnd: int = 77, *, visible: bool = True, minimized: bool = False) -> WindowInfo:
    return WindowInfo(
        hwnd,
        42,
        "demo.exe",
        "Form",
        "AegisNotes",
        (0, 0, 400, 300),
        visible=visible,
        minimized=minimized,
    )


def _sys(
    command: str,
    payload: str | None = None,
    *,
    target: Locator | None = None,
    **params: Any,
) -> Action:
    return Action(
        action_id="s1",
        type=ActionType.SYSTEM,
        target=target,
        payload=payload,
        params={"command": command, **params},
        origin="stress",
    )


class FakeUiaClient:
    def read_window(self, hwnd: int, *, max_depth: int, max_elements: int) -> RawTree:
        del hwnd, max_depth, max_elements
        return RawTree(root=RawNode(control_type=50032, rect=(0, 0, 400, 300)))

    def close(self) -> None:
        return None


class FakeProc:
    def __init__(self, exe: Path, *, windows: list[WindowInfo] | None = None) -> None:
        self._pids: set[int] = {42}
        self._windows = [_win()] if windows is None else list(windows)
        self.plan = LaunchPlan("portable", exe.parent, exe.name, exe, None, exe.stem, None)
        self._exit: int | None = None
        self._popen: Any = SimpleNamespace(pid=42)
        self.killed = 0
        self.launched_args: list[tuple[str, ...]] = []

    def pids(self) -> set[int]:
        return set(self._pids)

    def windows(self) -> list[WindowInfo]:
        return list(self._windows)

    def launch(self, args: tuple[str, ...] = ()) -> int:
        self.launched_args.append(tuple(args))
        self._pids = {99}
        self._exit = None
        self._popen = SimpleNamespace(pid=99)
        return 99

    def wait_window(self, timeout_s: float) -> WindowInfo | None:
        del timeout_s
        return _win(hwnd=88)

    def exit_code(self) -> int | None:
        return self._exit

    def kill(self) -> None:
        self.killed += 1
        self._pids = set()
        self._exit = 1


class FakeStressApi:
    def __init__(self) -> None:
        self.calls: list[tuple[Any, ...]] = []
        self.rect = (10, 20, 400, 300)
        self.pids: set[int] = {42}

    def show_window(self, hwnd: int, cmd: Any) -> None:
        self.calls.append(("show_window", hwnd, cmd))

    def set_window_rect(self, hwnd: int, x: int, y: int, w: int, h: int) -> bool:
        self.rect = (x, y, w, h)
        self.calls.append(("set_window_rect", hwnd, x, y, w, h))
        return True

    def window_rect(self, hwnd: int) -> tuple[int, int, int, int] | None:
        del hwnd
        return self.rect

    def work_area(self, hwnd: int) -> tuple[int, int, int, int]:
        del hwnd
        return (0, 0, 1280, 720)

    def window_dpi(self, hwnd: int) -> int:
        del hwnd
        return 96

    def post_dpi_changed(self, hwnd: int, dpi: int, rect: tuple[int, int, int, int]) -> bool:
        self.calls.append(("post_dpi_changed", hwnd, dpi, rect))
        return True

    def broadcast_setting_change(self, area: str, timeout_ms: int) -> None:
        self.calls.append(("broadcast_setting_change", area, timeout_ms))

    def clipboard_text(self) -> str | None:
        return "eski"

    def clipboard_formats(self) -> list[int]:
        return [13]

    def set_clipboard_text(self, text: str) -> bool:
        self.calls.append(("set_clipboard_text", text))
        return True

    def restore_clipboard(self, text: str | None, formats: list[int]) -> bool:
        self.calls.append(("restore_clipboard", text, formats))
        return True

    def send_ctrl_v(self, hwnd: int) -> bool:
        self.calls.append(("send_ctrl_v", hwnd))
        return True

    def process_memory_bytes(self, pid: int) -> int | None:
        del pid
        return 20 * 1024 * 1024

    def create_job(self) -> int:
        self.calls.append(("create_job",))
        return 501

    def assign_job(self, job: int, pid: int) -> bool:
        self.calls.append(("assign_job", job, pid))
        return True

    def set_job_memory_limit(self, job: int, limit_bytes: int | None) -> bool:
        self.calls.append(("set_job_memory_limit", job, limit_bytes))
        return True

    def close_handle(self, handle: int) -> None:
        self.calls.append(("close_handle", handle))

    def spawn(self, argv: Sequence[str], cwd: str | None) -> int:
        self.calls.append(("spawn", list(argv), cwd))
        self.pids.add(100)
        return 100

    def kill_pid(self, pid: int) -> None:
        self.calls.append(("kill_pid", pid))
        self.pids.discard(pid)

    def pids_of(self, exe: str) -> set[int]:
        del exe
        return set(self.pids)


class FakeRegistry:
    def __init__(self, initial: dict[tuple[Hive, str, str], tuple[Any, int]] | None = None) -> None:
        self.values: dict[tuple[Hive, str, str], tuple[Any, int]] = dict(initial or {})
        self.keys: set[tuple[Hive, str]] = {(h, p) for h, p, _ in self.values}

    def key_exists(self, hive: Hive, path: str) -> bool:
        return (hive, path) in self.keys

    def get_value(self, hive: Hive, path: str, name: str) -> tuple[Any, int] | None:
        return self.values.get((hive, path, name))

    def set_value(self, hive: Hive, path: str, name: str, value: Any, reg_type: int) -> None:
        self.keys.add((hive, path))
        self.values[(hive, path, name)] = (value, reg_type)

    def delete_value(self, hive: Hive, path: str, name: str) -> None:
        self.values.pop((hive, path, name), None)

    def delete_key(self, hive: Hive, path: str) -> None:
        self.keys.discard((hive, path))

    def export_tree(self, hive: Hive, path: str) -> dict[str, Any] | None:
        del hive, path
        return None

    def import_tree(self, hive: Hive, path: str, tree: dict[str, Any] | None) -> None:
        del hive, path, tree


def _make_driver(
    tmp_path: Path,
    proc: FakeProc,
    *,
    stress_ops: Any = None,
    with_guard: bool = True,
) -> driver_mod.WindowsDriver:
    clock = FakeClock(start=10.0)
    drv = driver_mod.WindowsDriver(
        RunConfig(),
        clock,
        tmp_path,
        allow_unisolated=True,
        uia_factory=lambda _t: FakeUiaClient(),  # type: ignore[arg-type,return-value]
    )
    drv.plan = proc.plan
    drv.proc = proc  # type: ignore[assignment]
    drv.uia = FakeUiaClient()  # type: ignore[assignment]
    drv._entry_points = EntryPoints()
    if with_guard:
        reg = FakeRegistry({("HKCU", THEME_KEY, THEME_VALUE): (1, REG_DWORD)})
        drv._wer_guard = WindowsRegistryGuard(tmp_path / "guard.json", backend=reg)
    drv.stress_ops = stress_ops
    drv.performer = WinInputPerformer(
        drv.proc,
        drv.uia,
        drv.cfg,
        drv.clock,
        drv.launch,
        drv.reset_app_state,
        drv._note_back_close,
        drv._relaunch_with,
        drv.entry_points,
        stress_ops=drv.stress_ops,
        kill_background=drv._kill_background,
        capabilities=drv.capabilities,
    )
    return drv


def test_capabilities_guard_and_aumid_conditions(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    expected_base = {
        Capability.MEMORY_PRESSURE,
        Capability.PROCESS_KILL,
        Capability.WINDOW_RESIZE,
        Capability.DPI_CHANGE,
        Capability.SECOND_INSTANCE,
        Capability.CLIPBOARD,
    }
    monkeypatch.setattr(driver_mod.win32, "IS_WINDOWS", False)
    drv = driver_mod.WindowsDriver(RunConfig(), FakeClock(), tmp_path, allow_unisolated=True)
    caps_no_guard = drv.capabilities()
    assert expected_base <= caps_no_guard
    assert Capability.THEME_CHANGE not in caps_no_guard  # guard kurulamayacak (Windows değil, fabrika yok)

    # Orkestratör yetenekleri setup'tan önce okur: guard'ı kuracak koşul varsa tema baştan bildirilir.
    monkeypatch.setattr(driver_mod.win32, "IS_WINDOWS", True)
    assert (
        Capability.THEME_CHANGE
        in driver_mod.WindowsDriver(RunConfig(), FakeClock(), tmp_path, allow_unisolated=True).capabilities()
    )
    monkeypatch.setattr(driver_mod.win32, "IS_WINDOWS", False)

    drv._wer_guard = WindowsRegistryGuard(tmp_path / "g.json", backend=FakeRegistry())
    assert Capability.THEME_CHANGE in drv.capabilities()

    aumid_plan = LaunchPlan(
        "aumid",
        tmp_path,
        None,
        None,
        "Pkg_123!App",
        "Pkg",
        "Pkg_123",
    )
    drv_aumid = driver_mod.WindowsDriver(
        RunConfig(), FakeClock(), tmp_path, allow_unisolated=True, launch_plan=aumid_plan
    )
    caps_aumid = drv_aumid.capabilities()
    assert Capability.SECOND_INSTANCE not in caps_aumid
    assert Capability.WINDOW_RESIZE in caps_aumid
    assert Capability.PROCESS_KILL in caps_aumid


def test_system_commands_forward_to_stress_ops_with_target_and_paste_click(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    exe = tmp_path / "app" / "demo.exe"
    proc = FakeProc(exe)
    win = _win(hwnd=77)
    monkeypatch.setattr(input_mod.win32, "foreground_window", lambda: 77)
    monkeypatch.setattr(input_mod.win32, "window_info", lambda _hwnd: win)
    clicks: list[tuple[int, int]] = []
    monkeypatch.setattr(input_mod.win32, "mouse_click", lambda x, y: clicks.append((x, y)))

    recorded: list[tuple[str, dict[str, Any], str | None, StressTarget]] = []

    class SpyStressOps:
        def run(
            self,
            command: str,
            params: dict[str, Any],
            payload: str | None,
            ctx: StressTarget,
        ) -> dict[str, Any]:
            recorded.append((command, dict(params), payload, ctx))
            return {"ran": command}

        def close(self) -> None:
            return None

    drv = _make_driver(tmp_path, proc, stress_ops=SpyStressOps(), with_guard=True)
    expected_target = StressTarget(hwnd=77, pid=42, exe=str(exe), cwd=str(exe.parent))

    for cmd, extra_params, payload in (
        ("resize", {"size": "tiny"}, None),
        ("dpi_change", {"dpi": 144}, None),
        ("theme_toggle", {}, None),
        ("second_instance", {"wait_ms": 100}, None),
        ("paste", {}, "merhaba"),
        ("trim_memory", {"level": "RUNNING_CRITICAL"}, None),
    ):
        res = drv.perform(_sys(cmd, payload, **extra_params))
        assert res.ok
        assert res.achieved == {"ran": cmd}
        got_cmd, got_params, got_payload, got_target = recorded[-1]
        assert got_cmd == cmd
        assert got_params["command"] == cmd
        assert got_payload == payload
        assert got_target == expected_target

    # paste'te action.target verilirse önce o öğeye tıklanır.
    bounds = Bounds(x1=20, y1=40, x2=120, y2=80)
    loc = Locator(resource_id="note_box", class_name="Edit", structural_path="0", bounds=bounds)
    elem = UIElement(
        element_id="e1",
        element_type=ElementType.INPUT,
        bounds=bounds,
        locator=loc,
        editable=True,
    )
    drv._last_screen = ScreenState(
        screen_hash="s:1",
        abstraction_level=1,
        foreground_app="demo.exe",
        window_name="AegisNotes",
        is_target_app=True,
        elements=(elem,),
        captured_at=10.0,
    )
    paste_res = drv.perform(_sys("paste", "icerik", target=loc))
    assert paste_res.ok
    assert clicks == [(70, 60)]
    assert paste_res.resolved_bounds == bounds
    assert paste_res.achieved == {"ran": "paste"}

    # Bilinmeyen komut -> UNSUPPORTED.
    unknown = drv.perform(_sys("not_a_command"))
    assert (unknown.ok, unknown.error_code) == (False, UNSUPPORTED)


def test_stress_refused_maps_to_error_code(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    proc = FakeProc(tmp_path / "demo.exe")
    monkeypatch.setattr(input_mod.win32, "foreground_window", lambda: 77)
    monkeypatch.setattr(input_mod.win32, "window_info", lambda _hwnd: _win(hwnd=77))

    class RefusingOps:
        def run(
            self,
            command: str,
            params: dict[str, Any],
            payload: str | None,
            ctx: StressTarget,
        ) -> dict[str, Any]:
            del command, params, payload, ctx
            raise StressRefused("CLIPBOARD_BUSY", "Pano kullanılamıyor")

        def close(self) -> None:
            return None

    drv = _make_driver(tmp_path, proc, stress_ops=RefusingOps())
    res = drv.perform(_sys("paste", "metin"))
    assert res.ok is False
    assert res.error_code == "CLIPBOARD_BUSY"
    assert res.error_detail == "Pano kullanılamıyor"


def test_kill_background_foreground_refused_minimized_kills_no_crash_and_recents_relaunch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    proc = FakeProc(tmp_path / "demo.exe")
    drv = _make_driver(tmp_path, proc, stress_ops=None)

    # 1. Hedef önde ve küçültülmemiş: reddedilir.
    fg_win = _win(hwnd=77, visible=True, minimized=False)
    monkeypatch.setattr(input_mod.win32, "foreground_window", lambda: 77)
    monkeypatch.setattr(input_mod.win32, "window_info", lambda _hwnd: fg_win)
    monkeypatch.setattr(input_mod.win32, "is_iconic", lambda _hwnd: False)

    refused = drv.perform(_sys("kill_background"))
    assert refused.ok is False
    assert refused.error_code == TARGET_IN_FOREGROUND
    assert proc.killed == 0

    # 2. Hedef küçültülmüş (IsIconic=True): süreç öldürülür ve çökme olayı üretilmez.
    monkeypatch.setattr(input_mod.win32, "is_iconic", lambda _hwnd: True)
    killed = drv.perform(_sys("kill_background"))
    assert killed.ok is True
    assert killed.achieved == {"killed": True}
    assert proc.killed == 1
    assert proc.pids() == set()
    assert drv.drain_events() == []

    # 3. FOREGROUND via=recents ile uygulama yeniden başlatılır.
    monkeypatch.setattr(driver_mod.win32, "process_elevated", lambda _pid: False)
    monkeypatch.setattr(driver_mod.win32, "self_elevated", lambda: False)
    monkeypatch.setattr(driver_mod.win32, "activate", lambda _hwnd: True)
    relaunch = drv.perform(
        Action(
            action_id="fg1",
            type=ActionType.FOREGROUND,
            params={"via": "recents"},
            origin="stress",
        )
    )
    assert relaunch.ok is True
    assert relaunch.achieved == {"method": "relaunch"}
    assert len(proc.launched_args) == 1

    # Yeniden başlatmadan sonraki gerçek ölüm yine olay üretir.
    proc._pids = set()
    proc._exit = -1073741819
    events = drv.drain_events()
    assert [e.type for e in events] == [DeviceEventType.EXIT_INFO, DeviceEventType.CRASH_NATIVE]


def test_setup_wires_stress_api_and_teardown_order_and_close_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app_dir = tmp_path / "app"
    app_dir.mkdir()
    exe = (app_dir / "demo.exe").resolve()
    exe.touch()
    target = TargetSpec(artifact_path=app_dir, platform=Platform.WINDOWS)

    monkeypatch.setattr(driver_mod.win32, "IS_WINDOWS", False)
    monkeypatch.setattr(driver_mod.win32, "set_dpi_awareness", lambda: True)
    monkeypatch.setattr(driver_mod.AppProcess, "preexisting", lambda self: [])
    monkeypatch.setattr(driver_mod.AppProcess, "kill", lambda self, grace_s=3.0: None)
    monkeypatch.setattr(driver_mod.AppProcess, "pids", lambda self: set())
    monkeypatch.setattr(driver_mod.AppProcess, "windows", lambda self: [])

    order: list[str] = []
    reg = FakeRegistry({("HKCU", THEME_KEY, THEME_VALUE): (1, REG_DWORD)})

    class TrackingGuard(WindowsRegistryGuard):
        def restore_all(self) -> list[str]:
            order.append("restore_all")
            return super().restore_all()

    api = FakeStressApi()
    drv = driver_mod.WindowsDriver(
        RunConfig(),
        FakeClock(),
        tmp_path / "run1",
        allow_unisolated=True,
        uia_factory=lambda _t: FakeUiaClient(),  # type: ignore[arg-type,return-value]
        wer_guard_factory=lambda p: TrackingGuard(p, backend=reg),
        stress_api=api,
    )
    drv.setup(target, None)
    assert isinstance(drv.stress_ops, WinStressOps)
    assert Capability.THEME_CHANGE in drv.capabilities()

    # Tema değiştir -> guard kaydetti, değer 0 oldu.
    res = drv.perform(_sys("theme_toggle"))
    assert res.ok
    assert reg.get_value("HKCU", THEME_KEY, THEME_VALUE) == (0, REG_DWORD)

    orig_close = drv.stress_ops.close

    def tracked_close() -> None:
        order.append("stress_close")
        orig_close()

    drv.stress_ops.close = tracked_close  # type: ignore[method-assign]
    drv.teardown()

    assert order == ["stress_close", "restore_all"]
    assert reg.get_value("HKCU", THEME_KEY, THEME_VALUE) == (1, REG_DWORD)

    # stress_ops.close hata fırlatırsa stress_close_failed bildirimi eklenir ve restore_all yine çalışır.
    order2: list[str] = []

    class TrackingGuard2(WindowsRegistryGuard):
        def restore_all(self) -> list[str]:
            order2.append("restore_all")
            return super().restore_all()

    drv2 = driver_mod.WindowsDriver(
        RunConfig(),
        FakeClock(),
        tmp_path / "run2",
        allow_unisolated=True,
        uia_factory=lambda _t: FakeUiaClient(),  # type: ignore[arg-type,return-value]
        wer_guard_factory=lambda p: TrackingGuard2(p, backend=FakeRegistry()),
        stress_api=FakeStressApi(),
    )
    drv2.setup(target, None)
    assert drv2.stress_ops is not None

    def failing_close() -> None:
        order2.append("stress_close")
        raise RuntimeError("kapatma hatası")

    drv2.stress_ops.close = failing_close  # type: ignore[method-assign]
    drv2.teardown()

    assert order2 == ["stress_close", "restore_all"]
    notices = drv2.drain_notices()
    assert any(n["name"] == "stress_close_failed" and "kapatma hatası" in n["error"] for n in notices)
