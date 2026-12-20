"""WindowsDriver saldırı yüzeyi, giriş noktaları ve yeniden başlatma birim testleri (W8)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from aegis.core.clock import FakeClock
from aegis.core.config import RunConfig
from aegis.core.models import (
    Action,
    ActionType,
    Capability,
    DeviceEventType,
    EntryPoints,
    Platform,
    TargetSpec,
)
from aegis.drivers.base import UNSUPPORTED
from aegis.drivers.windows import driver as driver_mod
from aegis.drivers.windows.input import FILE_NOT_FOUND, LAUNCH_FAILED, WinInputPerformer
from aegis.drivers.windows.process import LaunchPlan
from aegis.drivers.windows.surface import CLASSES_PATH, Hive
from aegis.drivers.windows.types import RawNode, RawTree, WindowInfo


def _win(hwnd: int = 10, title: str = "AegisNotes") -> WindowInfo:
    return WindowInfo(hwnd, 42, "demo.exe", "Form", title, (0, 0, 400, 300))


def _act(action_type: ActionType, payload: str | None = None, /, **params: Any) -> Action:
    return Action(action_id="a", type=action_type, payload=payload, params=params, origin="fuzzer")


class FakeUiaClient:
    def read_window(self, hwnd: int, *, max_depth: int, max_elements: int) -> RawTree:
        del hwnd, max_depth, max_elements
        return RawTree(root=RawNode(control_type=50032, rect=(0, 0, 400, 300)))

    def close(self) -> None:
        return None


class FakeProc:
    def __init__(
        self,
        *,
        pids: set[int] | None = None,
        pids_seq: list[set[int]] | None = None,
        windows: list[WindowInfo] | None = None,
        exit_value: int | None = None,
        launch_error: Exception | None = None,
    ) -> None:
        self._pids = {42} if pids is None else set(pids)
        self._pids_seq = list(pids_seq) if pids_seq is not None else None
        self._windows = [_win()] if windows is None else list(windows)
        self.plan = LaunchPlan("portable", Path("."), "demo.exe", Path("demo.exe"), None, "demo", None)
        self._exit = exit_value
        self._launch_error = launch_error
        self._popen: Any = SimpleNamespace(pid=42)
        self.killed = 0
        self.launched_args: list[tuple[str, ...]] = []

    def pids(self) -> set[int]:
        if self._pids_seq is not None:
            return set(self._pids_seq.pop(0) if len(self._pids_seq) > 1 else self._pids_seq[0])
        return set(self._pids)

    def windows(self) -> list[WindowInfo]:
        return list(self._windows)

    def launch(self, args: tuple[str, ...] = ()) -> int:
        if self._launch_error is not None:
            raise self._launch_error
        self.launched_args.append(tuple(args))
        self._popen = SimpleNamespace(pid=42)
        return 42

    def wait_window(self, timeout_s: float) -> WindowInfo | None:
        del timeout_s
        return self._windows[0] if self._windows else None

    def exit_code(self) -> int | None:
        return self._exit

    def kill(self) -> None:
        self.killed += 1


class FakeClassesReader:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.calls = 0
        self._subkeys: dict[tuple[Hive, str], list[str]] = {}
        self._values: dict[tuple[Hive, str, str], str] = {}

    def set_value(self, hive: Hive, rel_path: str, name: str, data: str) -> None:
        parent = CLASSES_PATH
        for part in [p for p in rel_path.split("\\") if p]:
            children = self._subkeys.setdefault((hive, parent.casefold()), [])
            if part not in children:
                children.append(part)
            parent = f"{parent}\\{part}"
        self._values[(hive, f"{CLASSES_PATH}\\{rel_path}".casefold(), name.casefold())] = data

    def subkeys(self, hive: Hive, path: str) -> list[str]:
        self.calls += 1
        if self.fail:
            raise OSError("kayıt defteri okunamadı")
        return list(self._subkeys.get((hive, path.casefold()), ()))

    def default_value(self, hive: Hive, path: str) -> str | None:
        return self.value(hive, path, "")

    def value(self, hive: Hive, path: str, name: str) -> str | None:
        return self._values.get((hive, path.casefold(), name.casefold()))


def _make_driver(
    tmp_path: Path,
    proc: FakeProc,
    *,
    ep: EntryPoints | None = None,
    clock: FakeClock | None = None,
) -> driver_mod.WindowsDriver:
    drv = driver_mod.WindowsDriver(
        RunConfig(),
        clock or FakeClock(start=10.0),
        tmp_path,
        allow_unisolated=True,
        uia_factory=lambda _t: FakeUiaClient(),  # type: ignore[arg-type,return-value]
    )
    drv.plan = proc.plan
    drv.proc = proc  # type: ignore[assignment]
    drv.uia = FakeUiaClient()  # type: ignore[assignment]
    drv._entry_points = ep if ep is not None else EntryPoints()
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
    )
    return drv


def test_capabilities_include_deep_link_and_component_launch(tmp_path: Path) -> None:
    caps = driver_mod.WindowsDriver(RunConfig(), FakeClock(), tmp_path, allow_unisolated=True).capabilities()
    assert Capability.DEEP_LINK in caps
    assert Capability.COMPONENT_LAUNCH in caps


def test_open_deep_link_with_template_without_template_and_pad(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    activated: list[int] = []
    monkeypatch.setattr(driver_mod.win32, "activate", lambda hwnd: activated.append(hwnd) or True)

    proc = FakeProc(windows=[_win(hwnd=77, title="Notlar")])
    ep = EntryPoints(schemes=("aegisnotes",), commands={"aegisnotes": r'"C:\App\demo.exe" --uri "%1"'})
    drv = _make_driver(tmp_path, proc, ep=ep)

    r1 = drv.perform(_act(ActionType.OPEN_DEEP_LINK, "aegisnotes://open/", pad=4, settle_ms=200))
    assert r1.ok
    assert proc.killed == 1
    assert proc.launched_args[-1] == ("--uri", "aegisnotes://open/AAAA")
    assert r1.achieved == {
        "pid": 42,
        "exited": False,
        "exit_code": None,
        "exit_kind": None,
        "window": True,
        "args_chars": len("--uri") + len("aegisnotes://open/AAAA"),
    }
    assert drv._last_target_hwnd == 77
    assert activated == [77]

    r2 = drv.perform(_act(ActionType.OPEN_DEEP_LINK, "unknown://test", settle_ms=100))
    assert r2.ok
    assert proc.launched_args[-1] == ("unknown://test",)


def test_start_component_file_argv_unknown_kind_and_launch_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(driver_mod.win32, "activate", lambda _hwnd: True)
    sample = tmp_path / "bozuk.aegisnote"
    sample.write_text("{", encoding="utf-8")
    plain = tmp_path / "duz.bin"
    plain.write_bytes(b"\x00")

    proc = FakeProc()
    ep = EntryPoints(file_types=(".aegisnote",), commands={".aegisnote": r'"C:\App\demo.exe" --open "%1"'})
    drv = _make_driver(tmp_path, proc, ep=ep)

    # Dosya var: şablonlu ve şablonsuz.
    assert drv.perform(_act(ActionType.START_COMPONENT, kind="file", file=str(sample), settle_ms=100)).ok
    assert proc.launched_args[-1] == ("--open", str(sample))
    assert drv.perform(_act(ActionType.START_COMPONENT, kind="file", file=str(plain), settle_ms=100)).ok
    assert proc.launched_args[-1] == (str(plain),)

    # Dosya yok / params.file eksik -> FILE_NOT_FOUND.
    missing = str(tmp_path / "yok.aegisnote")
    r_missing = drv.perform(_act(ActionType.START_COMPONENT, kind="file", file=missing))
    assert (r_missing.ok, r_missing.error_code) == (False, FILE_NOT_FOUND)
    r_nofile = drv.perform(_act(ActionType.START_COMPONENT, kind="file"))
    assert (r_nofile.ok, r_nofile.error_code) == (False, FILE_NOT_FOUND)

    # argv aynen iletilir; bilinmeyen kind -> UNSUPPORTED.
    r_argv = drv.perform(_act(ActionType.START_COMPONENT, kind="argv", args=["--flag", "değer"]))
    assert r_argv.ok
    assert proc.launched_args[-1] == ("--flag", "değer")
    assert r_argv.achieved["args_chars"] == len("--flag") + len("değer")
    r_bad = drv.perform(_act(ActionType.START_COMPONENT, kind="service"))
    assert (r_bad.ok, r_bad.error_code) == (False, UNSUPPORTED)

    # Başlatma hatası (OSError) -> LAUNCH_FAILED.
    proc._launch_error = OSError("erişim engellendi")
    r_err = drv.perform(_act(ActionType.START_COMPONENT, kind="argv", args=["--x"]))
    assert (r_err.ok, r_err.error_code) == (False, LAUNCH_FAILED)


def test_relaunch_crash_during_settle_reports_exited_and_w5_events(tmp_path: Path) -> None:
    clock = FakeClock(start=50.0)
    proc = FakeProc(pids_seq=[{42}, {42}, set()], windows=[], exit_value=-532462766)
    drv = _make_driver(tmp_path, proc, clock=clock)

    res = drv.perform(_act(ActionType.OPEN_DEEP_LINK, "aegisnotes://open/abc", settle_ms=2000))
    assert res.ok
    assert res.achieved["exited"] is True
    assert res.achieved["exit_code"] == -532462766
    assert res.achieved["exit_kind"] == "managed_crash"
    assert res.achieved["window"] is False
    assert clock.now() < 51.0

    events = drv.drain_events()
    assert [e.type for e in events] == [DeviceEventType.EXIT_INFO, DeviceEventType.CRASH_MANAGED]
    assert events[0].metadata["exit_code_hex"] == "0xE0434352"


def test_foreground_via_recents_relaunches_dead_process(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    proc = FakeProc(pids=set(), windows=[_win(hwnd=55)])
    drv = _make_driver(tmp_path, proc)
    monkeypatch.setattr(driver_mod.win32, "process_elevated", lambda _pid: False)
    monkeypatch.setattr(driver_mod.win32, "self_elevated", lambda: False)
    monkeypatch.setattr(driver_mod.win32, "activate", lambda _hwnd: True)

    res = drv.perform(_act(ActionType.FOREGROUND, via="recents"))
    assert res.ok
    assert res.achieved == {"method": "relaunch"}
    assert len(proc.launched_args) == 1


def test_entry_points_caching_error_notice_and_setup_snapshots(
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

    reader = FakeClassesReader()
    reader.set_value("HKCU", "aegisnotes", "URL Protocol", "")
    reader.set_value("HKCU", r"aegisnotes\shell\open\command", "", f'"{exe}" --url "%1"')
    reader.set_value("HKCU", ".aegisnote", "", "AegisNotes.File")
    reader.set_value("HKLM", r"AegisNotes.File\shell\open\command", "", f'"{exe}" "%1"')

    snapshots: list[tuple[str, str]] = []

    class FakeGuard:
        def suppress_wer_ui(self) -> None:
            return None

        def configure_local_dumps(self, exe_name: str, dumps_dir: Path, *, is_admin: bool) -> None:
            del exe_name, dumps_dir, is_admin

        def snapshot_tree(self, hive: str, path: str) -> None:
            snapshots.append((hive, path))
            if path.endswith("AegisNotes.File"):
                raise OSError("izin yok")

        def restore_all(self) -> list[str]:
            return []

    drv = driver_mod.WindowsDriver(
        RunConfig(),
        FakeClock(),
        tmp_path / "run1",
        allow_unisolated=True,
        uia_factory=lambda _t: FakeUiaClient(),  # type: ignore[arg-type,return-value]
        wer_guard_factory=lambda _p: FakeGuard(),  # type: ignore[arg-type,return-value]
        classes_reader=reader,
    )
    assert drv.entry_points() == EntryPoints()
    assert reader.calls == 0

    drv.setup(target, None)
    assert snapshots == [
        ("HKCU", r"Software\Classes\aegisnotes"),
        ("HKCU", r"Software\Classes\.aegisnote"),
        ("HKCU", r"Software\Classes\AegisNotes.File"),
    ]
    assert any(n["name"] == "registry_snapshot_failed" for n in drv.drain_notices())

    calls_after_setup = reader.calls
    ep1 = drv.entry_points()
    assert ep1 == drv.entry_points()
    assert (ep1.schemes, ep1.file_types) == (("aegisnotes",), (".aegisnote",))
    assert reader.calls == calls_after_setup

    drv_fail = driver_mod.WindowsDriver(
        RunConfig(),
        FakeClock(),
        tmp_path / "run2",
        allow_unisolated=True,
        uia_factory=lambda _t: FakeUiaClient(),  # type: ignore[arg-type,return-value]
        classes_reader=FakeClassesReader(fail=True),
    )
    drv_fail.setup(target, None)
    assert drv_fail.entry_points() == EntryPoints()
    assert any(n["name"] == "entry_points_failed" for n in drv_fail.drain_notices())
