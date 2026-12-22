"""WindowsDriver Java Access Bridge kararı ve okuması (W9b / ADR 0048 §8) testleri."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from aegis.core.clock import FakeClock
from aegis.core.config import RunConfig
from aegis.core.errors import DriverError
from aegis.core.models import ElementType, EntryPoints
from aegis.drivers.windows import driver as driver_mod
from aegis.drivers.windows import jab
from aegis.drivers.windows.process import LaunchPlan
from aegis.drivers.windows.types import RawNode, RawTree, WindowInfo

EMPTY = RawTree(root=RawNode(control_type=50032, name="Swing", rect=(0, 0, 800, 600), children=()))
BUTTON = jab.JabNode(
    "push button", "Ayarlar...", "", frozenset({"showing", "enabled"}), (10, 10, 60, 30), "0/1", True
)


class FakeUia:
    def read_window(self, hwnd: int, *, max_depth: int, max_elements: int) -> RawTree:
        return EMPTY

    def close(self) -> None:
        return None


class FakeProc:
    def __init__(self, kind: str = "exe") -> None:
        self.plan = LaunchPlan(kind, Path("."), "app.exe", Path("app.exe"), None, "app", None)  # type: ignore[arg-type]
        self.pid = 42
        self.killed = 0
        self.launches: list[dict[str, str] | None] = []

    def pids(self) -> set[int]:
        return {self.pid}

    def windows(self) -> list[WindowInfo]:
        return [_window(self.pid)]

    def launch(self, args: Any = (), *, env: dict[str, str] | None = None) -> int:
        self.launches.append(env)
        self.pid += 1
        return self.pid

    def wait_window(self, timeout_s: float) -> WindowInfo:
        return _window(self.pid)

    def exit_code(self) -> int | None:
        return None

    def kill(self) -> None:
        self.killed += 1


class FakeClient:
    def __init__(self, nodes: list[jab.JabNode]) -> None:
        self.nodes = nodes
        self.closed = False

    def is_java_window(self, hwnd: int) -> bool:
        return True

    def read_window(self, hwnd: int, **_kwargs: Any) -> list[jab.JabNode]:
        return self.nodes

    def close(self) -> None:
        self.closed = True


def _window(pid: int) -> WindowInfo:
    return WindowInfo(10, pid, "app.exe", "SunAwtFrame", "Swing", (0, 0, 800, 600))


def _java_home(tmp_path: Path, modules: str = "java.base jdk.accessibility") -> Path:
    home = tmp_path / "jdk"
    (home / "bin").mkdir(parents=True)
    (home / "release").write_text(f'JAVA_VERSION="21.0.5"\nMODULES="{modules}"\n', encoding="utf-8")
    for dll in (jab.JAB_CLIENT_DLL, jab.JAB_SERVER_DLL):
        (home / "bin" / dll).write_bytes(b"MZ")
    return home


def _driver(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    home: Path | None,
    *,
    mode: str = "auto",
    kind: str = "exe",
    client: FakeClient | None = None,
) -> tuple[driver_mod.WindowsDriver, FakeProc, list[Path]]:
    proc = FakeProc(kind)
    started: list[Path] = []

    def start(dll: Path) -> FakeClient:
        started.append(dll)
        if client is None:
            raise DriverError("yüklenemedi")
        return client

    monkeypatch.setattr(driver_mod.win32, "IS_WINDOWS", False)
    monkeypatch.setattr(driver_mod.win32, "process_elevated", lambda _pid: False)
    monkeypatch.setattr(driver_mod.win32, "self_elevated", lambda: False)
    monkeypatch.setattr(driver_mod.win32, "activate", lambda _hwnd: True)
    monkeypatch.setattr(driver_mod.win32, "foreground_window", lambda: 10)
    monkeypatch.setattr(driver_mod.win32, "window_info", lambda _hwnd: _window(proc.pid))
    monkeypatch.setattr(jab, "java_home_of", lambda _pids: home)
    monkeypatch.setattr(jab.JabClient, "start", staticmethod(start))
    drv = driver_mod.WindowsDriver(
        RunConfig.model_validate({"platform": {"windows": {"java_access_bridge": mode}}}),
        FakeClock(start=10.0),
        tmp_path / "run",
        allow_unisolated=True,
        uia_factory=lambda _t: FakeUia(),  # type: ignore[arg-type,return-value]
    )
    drv.plan = proc.plan
    drv.proc = proc  # type: ignore[assignment]
    drv.uia = FakeUia()  # type: ignore[assignment]
    drv._entry_points = EntryPoints()
    return drv, proc, started


def _notices(drv: driver_mod.WindowsDriver, name: str) -> list[dict[str, Any]]:
    return [notice for notice in drv.drain_notices() if notice["name"] == name]


def test_bridge_restarts_once_and_screen_uses_jab_elements(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = FakeClient([BUTTON])
    drv, proc, started = _driver(tmp_path, monkeypatch, _java_home(tmp_path), client=client)
    drv._extra_env = {"WEBVIEW2": "x"}

    screen = drv.get_screen()

    assert screen.tree_available
    assert [(e.element_type, e.text) for e in screen.elements] == [(ElementType.BUTTON, "Ayarlar...")]
    assert proc.killed == 1
    # Chromium ortamı ile Java ortamı birbirini ezmez.
    assert proc.launches == [{"WEBVIEW2": "x", jab.JAVA_TOOL_OPTIONS: jab.JAB_TOOL_OPTION}]
    # DLL uygulama kopyasından değil koşu klasöründen yüklenir.
    assert started == [tmp_path / "run" / "jab" / jab.JAB_CLIENT_DLL]
    assert started[0].is_file()
    notices = drv.drain_notices()
    assert {
        "name": "java_access_bridge",
        "applied": True,
        "reason": "awt_window_without_uia",
        "java_home_version": "21.0.5",
    } in notices
    assert {"name": "jab_tree", "elements": 1} in notices

    drv.get_screen()
    assert proc.killed == 1
    assert _notices(drv, "jab_tree") == []  # bildirimler boşaltıldıktan sonra da bir kez

    drv.teardown()
    assert client.closed
    assert not (tmp_path / "run" / "jab").exists()


def test_unsupported_runtime_is_never_restarted(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    drv, proc, started = _driver(tmp_path, monkeypatch, _java_home(tmp_path, "java.base java.desktop"))
    assert not drv.get_screen().tree_available
    drv.get_screen()
    assert (proc.killed, started) == (0, [])
    assert _notices(drv, "java_access_bridge") == [
        {"name": "java_access_bridge", "applied": False, "reason": "no_jdk_accessibility"}
    ]


def test_missing_home_and_aumid(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    drv, _, _ = _driver(tmp_path, monkeypatch, None)
    drv.get_screen()
    assert _notices(drv, "java_access_bridge")[0]["reason"] == "java_home_not_found"
    drv, proc, _ = _driver(tmp_path, monkeypatch, _java_home(tmp_path), kind="aumid")
    drv.get_screen()
    assert _notices(drv, "java_access_bridge")[0]["reason"] == "aumid"
    assert proc.killed == 0


def test_client_failure_keeps_app_running(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    drv, proc, _ = _driver(tmp_path, monkeypatch, _java_home(tmp_path), client=None)
    assert not drv.get_screen().tree_available
    notice = _notices(drv, "java_access_bridge")[0]
    assert (notice["applied"], notice["reason"]) == (False, "client_failed")
    assert (proc.killed, drv._java_env) == (0, {})


def test_never_does_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    drv, proc, started = _driver(tmp_path, monkeypatch, _java_home(tmp_path), mode="never")
    assert not drv.get_screen().tree_available
    assert (proc.killed, started, _notices(drv, "java_access_bridge")) == (0, [], [])


def test_jab_without_actionable_elements_stays_blind(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    drv, _, _ = _driver(tmp_path, monkeypatch, _java_home(tmp_path), client=FakeClient([]))
    assert not drv.get_screen().tree_available
    assert _notices(drv, "jab_tree") == []
