"""WindowsDriver Chromium erişilebilirliği (`--force-renderer-accessibility`, W9 / ADR 0047 §5) testleri."""

from __future__ import annotations

import os
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from aegis.core.clock import FakeClock
from aegis.core.config import RunConfig
from aegis.core.models import Action, ActionType, EntryPoints, Platform, TargetSpec
from aegis.drivers.windows import driver as driver_mod
from aegis.drivers.windows import process as process_mod
from aegis.drivers.windows.input import WinInputPerformer
from aegis.drivers.windows.process import AppProcess, LaunchPlan, build_launch_env
from aegis.drivers.windows.types import RawNode, RawTree, WindowInfo

CT_BUTTON = 50000
CT_CHECKBOX = 50002
CT_EDIT = 50004
CT_DOCUMENT = 50030
CT_WINDOW = 50032
CT_PANE = 50033


def _cfg(mode: str) -> RunConfig:
    return RunConfig.model_validate({"platform": {"windows": {"chromium_accessibility": mode}}})


def _win(hwnd: int = 10, pid: int = 42, title: str = "WebApp") -> WindowInfo:
    return WindowInfo(hwnd, pid, "webapp.exe", "Chrome_WidgetWin_1", title, (0, 0, 800, 600))


def _node(ct: int, **kwargs: Any) -> RawNode:
    defaults: dict[str, Any] = {"rect": (10, 10, 200, 80)}
    defaults.update(kwargs)
    return RawNode(control_type=ct, **defaults)


def _tree(*children: RawNode, title: str = "WebApp") -> RawTree:
    return RawTree(root=RawNode(control_type=CT_WINDOW, name=title, rect=(0, 0, 800, 600), children=children))


class SequenceUiaClient:
    def __init__(self, trees: Sequence[RawTree]) -> None:
        self._trees = list(trees)
        self.calls = 0

    def read_window(self, hwnd: int, *, max_depth: int, max_elements: int) -> RawTree:
        del hwnd, max_depth, max_elements
        self.calls += 1
        return self._trees.pop(0) if len(self._trees) > 1 else self._trees[0]

    def close(self) -> None:
        return None


class RecordingProc:
    def __init__(
        self,
        *,
        plan: LaunchPlan | None = None,
        initial_pid: int = 42,
        next_pid: int = 99,
        initial_hwnd: int = 10,
        next_hwnd: int = 20,
        on_kill: Callable[[], None] | None = None,
    ) -> None:
        self.plan = plan or LaunchPlan(
            "portable", Path("."), "webapp.exe", Path("webapp.exe"), None, "webapp", None
        )
        self._pid = initial_pid
        self._next_pid = next_pid
        self._hwnd = initial_hwnd
        self._next_hwnd = next_hwnd
        self._alive = True
        self._exit: int | None = None
        self._popen: Any = SimpleNamespace(pid=initial_pid)
        self.killed = 0
        self.launches: list[tuple[tuple[str, ...], dict[str, str] | None]] = []
        self._on_kill = on_kill

    def pids(self) -> set[int]:
        return {self._pid} if self._alive else set()

    def windows(self) -> list[WindowInfo]:
        return [_win(hwnd=self._hwnd, pid=self._pid)] if self._alive else []

    def launch(
        self,
        args: Sequence[str] = (),
        *,
        env: Mapping[str, str] | None = None,
    ) -> int:
        self.launches.append((tuple(args), dict(env) if env is not None else None))
        self._pid = self._next_pid
        self._next_pid += 1
        self._hwnd = self._next_hwnd
        self._next_hwnd += 1
        self._alive = True
        self._exit = None
        self._popen = SimpleNamespace(pid=self._pid)
        return self._pid

    def wait_window(self, timeout_s: float) -> WindowInfo | None:
        del timeout_s
        return self.windows()[0] if self._alive else None

    def exit_code(self) -> int | None:
        return self._exit

    def kill(self) -> None:
        self.killed += 1
        self._alive = False
        self._exit = 1
        if self._on_kill is not None:
            self._on_kill()


def _wire_driver(
    tmp_path: Path,
    mode: str,
    proc: RecordingProc,
    uia: SequenceUiaClient,
    *,
    ep: EntryPoints | None = None,
) -> driver_mod.WindowsDriver:
    drv = driver_mod.WindowsDriver(
        _cfg(mode),
        FakeClock(start=10.0),
        tmp_path,
        allow_unisolated=True,
        uia_factory=lambda _t: uia,  # type: ignore[arg-type,return-value]
    )
    drv.plan = proc.plan
    drv.proc = proc  # type: ignore[assignment]
    drv.uia = uia  # type: ignore[assignment]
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


def _patch_win32_window(monkeypatch: pytest.MonkeyPatch, proc: RecordingProc) -> None:
    monkeypatch.setattr(driver_mod.win32, "IS_WINDOWS", False)
    monkeypatch.setattr(driver_mod.win32, "process_elevated", lambda _pid: False)
    monkeypatch.setattr(driver_mod.win32, "self_elevated", lambda: False)
    monkeypatch.setattr(driver_mod.win32, "activate", lambda _hwnd: True)
    monkeypatch.setattr(driver_mod.win32, "foreground_window", lambda: proc._hwnd)
    monkeypatch.setattr(
        driver_mod.win32,
        "window_info",
        lambda hwnd: _win(hwnd=hwnd, pid=proc._pid) if hwnd == proc._hwnd else None,
    )


def test_always_adds_flag_and_webview2_env_without_changing_os_environ(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app_dir = tmp_path / "app"
    app_dir.mkdir()
    (app_dir / "webapp.exe").write_bytes(b"MZ")
    target = TargetSpec(artifact_path=app_dir, platform=Platform.WINDOWS, launch_args=("--user-arg",))

    monkeypatch.delenv(driver_mod.WEBVIEW2_ARGS_ENV, raising=False)
    monkeypatch.setattr(driver_mod.win32, "IS_WINDOWS", False)
    monkeypatch.setattr(driver_mod.win32, "set_dpi_awareness", lambda: True)
    monkeypatch.setattr(driver_mod.win32, "process_elevated", lambda _pid: False)
    monkeypatch.setattr(driver_mod.win32, "self_elevated", lambda: False)
    monkeypatch.setattr(driver_mod.win32, "activate", lambda _hwnd: True)
    monkeypatch.setattr(process_mod, "require_windows", lambda _msg="": None)
    monkeypatch.setattr(AppProcess, "preexisting", lambda self: [])
    monkeypatch.setattr(AppProcess, "wait_window", lambda self, _t: _win(hwnd=33, pid=701))

    popen_calls: list[tuple[list[str], dict[str, Any]]] = []

    def fake_popen(cmd: list[str], **kwargs: Any) -> Any:
        popen_calls.append((list(cmd), dict(kwargs)))
        return SimpleNamespace(pid=701, poll=lambda: None, wait=lambda: 0xC0000005)

    monkeypatch.setattr(process_mod.subprocess, "Popen", fake_popen)

    drv = driver_mod.WindowsDriver(
        _cfg("always"),
        FakeClock(),
        tmp_path / "run",
        allow_unisolated=True,
        uia_factory=lambda _t: SequenceUiaClient([_tree()]),  # type: ignore[arg-type,return-value]
    )
    drv.setup(target, None)
    drv.launch()

    assert len(popen_calls) == 1
    cmd, kwargs = popen_calls[0]
    assert cmd[1:] == [driver_mod.CHROMIUM_A11Y_FLAG, "--user-arg"]
    child_env = kwargs["env"]
    assert child_env[driver_mod.WEBVIEW2_ARGS_ENV] == driver_mod.CHROMIUM_A11Y_FLAG
    assert driver_mod.WEBVIEW2_ARGS_ENV not in os.environ

    # Var olan WebView2 değişkeni boşlukla birleştirilir; os.environ değişmez.
    monkeypatch.setenv(driver_mod.WEBVIEW2_ARGS_ENV, "--lang=tr")
    drv.launch()
    _, kwargs2 = popen_calls[1]
    assert kwargs2["env"][driver_mod.WEBVIEW2_ARGS_ENV] == f"--lang=tr {driver_mod.CHROMIUM_A11Y_FLAG}"
    assert os.environ[driver_mod.WEBVIEW2_ARGS_ENV] == "--lang=tr"

    # Aynı bayrak zaten varsa yinelenmez.
    merged = build_launch_env(
        {driver_mod.WEBVIEW2_ARGS_ENV: driver_mod.CHROMIUM_A11Y_FLAG},
        base_env={driver_mod.WEBVIEW2_ARGS_ENV: f"--lang=tr {driver_mod.CHROMIUM_A11Y_FLAG}"},
    )
    assert merged[driver_mod.WEBVIEW2_ARGS_ENV] == f"--lang=tr {driver_mod.CHROMIUM_A11Y_FLAG}"


def test_aumid_does_not_apply_args_or_env_and_emits_notice(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pkg_dir = tmp_path / "pkg"
    pkg_dir.mkdir()
    aumid_plan = LaunchPlan("aumid", pkg_dir, None, None, "DemoPkg_1!App", "DemoPkg", "DemoPkg_1")

    # always + aumid: setup sırasında teknik bildirim, ek argüman/ortam yok.
    monkeypatch.setattr(driver_mod.win32, "IS_WINDOWS", False)
    monkeypatch.setattr(driver_mod.win32, "set_dpi_awareness", lambda: True)
    monkeypatch.setattr(AppProcess, "preexisting", lambda self: [])
    drv_always = driver_mod.WindowsDriver(
        RunConfig.model_validate(
            {"platform": {"windows": {"launch": "aumid", "chromium_accessibility": "always"}}}
        ),
        FakeClock(),
        tmp_path / "run_always",
        allow_unisolated=True,
        uia_factory=lambda _t: SequenceUiaClient([_tree()]),  # type: ignore[arg-type,return-value]
    )
    drv_always.setup(
        TargetSpec(artifact_path=pkg_dir, platform=Platform.WINDOWS, app_id="DemoPkg_1!App"), None
    )
    assert drv_always._extra_launch_args == ()
    assert drv_always._extra_env == {}
    assert drv_always.drain_notices() == [
        {"name": "chromium_accessibility", "applied": False, "reason": "aumid"}
    ]

    # auto + aumid + boş web ağacı: yeniden başlatma yok, aumid bildirimi bir kez yazılır.
    empty_web = _tree(_node(CT_PANE, class_name="Chrome_RenderWidgetHostHWND"))
    proc = RecordingProc(plan=aumid_plan)
    uia = SequenceUiaClient([empty_web, empty_web])
    _patch_win32_window(monkeypatch, proc)
    drv_auto = _wire_driver(tmp_path / "run_auto", "auto", proc, uia)

    drv_auto.get_screen()
    drv_auto.get_screen()

    assert proc.killed == 0
    assert proc.launches == []
    assert drv_auto._extra_launch_args == ()
    assert drv_auto._extra_env == {}
    assert drv_auto.drain_notices() == [
        {"name": "chromium_accessibility", "applied": False, "reason": "aumid"}
    ]


def test_auto_empty_web_tree_restarts_once_emits_notice_and_avoids_crash_events(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    empty_web = _tree(
        _node(CT_PANE, class_name="Chrome_RenderWidgetHostHWND"),
        _node(CT_BUTTON, name="Yenile", patterns=frozenset({"invoke"})),
    )
    populated_web = _tree(
        _node(CT_PANE, class_name="Chrome_RenderWidgetHostHWND"),
        _node(CT_BUTTON, name="Bir", patterns=frozenset({"invoke"})),
        _node(CT_BUTTON, name="İki", patterns=frozenset({"invoke"})),
        _node(CT_BUTTON, name="Üç", patterns=frozenset({"invoke"})),
    )
    still_empty = _tree(_node(CT_DOCUMENT, framework_id="Chrome"))

    mid_restart_events: list[Any] = []
    proc = RecordingProc(
        initial_pid=42,
        next_pid=105,
        initial_hwnd=10,
        next_hwnd=25,
        on_kill=lambda: mid_restart_events.extend(drv.drain_events()),
    )
    uia = SequenceUiaClient([empty_web, populated_web, still_empty])
    _patch_win32_window(monkeypatch, proc)
    drv = _wire_driver(tmp_path, "auto", proc, uia)

    # Yabancı pencere ilk hedef gözlemi sayılmaz.
    foreign = WindowInfo(999, 888, "other.exe", "Other", "Other", (0, 0, 100, 100))
    monkeypatch.setattr(driver_mod.win32, "foreground_window", lambda: 999)
    monkeypatch.setattr(driver_mod.win32, "window_info", lambda _h: foreign)
    assert not drv.get_screen().is_target_app
    assert proc.killed == 0
    assert drv.drain_notices() == []
    # Yabancı pencereden gelen SYSTEM_DIALOG olayını temizle; yeniden başlatma aşağıda ölçülür.
    drv.drain_events()

    # İlk hedef ekran gözlemi: boş web ağacı (1 etkileşimli öğe < 3) → bir kez yeniden başlat + olay.
    _patch_win32_window(monkeypatch, proc)
    screen = drv.get_screen()

    assert screen.is_target_app
    assert len(screen.elements) == 4  # yeniden başlatma sonrası taze ekran okundu
    assert proc.killed == 1
    assert proc.launches == [
        (
            (driver_mod.CHROMIUM_A11Y_FLAG,),
            {driver_mod.WEBVIEW2_ARGS_ENV: driver_mod.CHROMIUM_A11Y_FLAG},
        )
    ]
    assert drv._known_pids == {105}
    assert drv.drain_notices() == [
        {
            "name": "chromium_accessibility",
            "applied": True,
            "reason": "empty_web_tree",
            "actionable_before": 1,
        }
    ]
    # Beklenen yeniden başlatma sırasında ve sonrasında çökme/çıkış/ANR olayı üretilmez.
    assert mid_restart_events == []
    assert drv.drain_events() == []

    # İkinci gözlemde ağaç yine boş görünse bile tekrar yeniden başlatılmaz.
    drv.get_screen()
    assert proc.killed == 1
    assert len(proc.launches) == 1
    assert drv.drain_notices() == []


def test_auto_chrome_framework_document_triggers_with_zero_actionable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    empty_doc = _tree(_node(CT_DOCUMENT, framework_id="Chrome"))
    proc = RecordingProc()
    uia = SequenceUiaClient([empty_doc, empty_doc])
    _patch_win32_window(monkeypatch, proc)
    drv = _wire_driver(tmp_path, "auto", proc, uia)

    drv.get_screen()

    assert proc.killed == 1
    assert len(proc.launches) == 1
    assert drv.drain_notices() == [
        {
            "name": "chromium_accessibility",
            "applied": True,
            "reason": "empty_web_tree",
            "actionable_before": 0,
        }
    ]


def test_auto_populated_web_tree_and_non_webview_do_not_restart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    populated = _tree(
        _node(CT_PANE, class_name="Chrome_RenderWidgetHostHWND"),
        _node(CT_BUTTON, name="Gönder", patterns=frozenset({"invoke"})),
        _node(CT_EDIT, name="Ad", patterns=frozenset({"value"}), value_readonly=False),
        _node(CT_CHECKBOX, name="Onay", patterns=frozenset({"toggle"})),
    )
    empty_web = _tree(_node(CT_PANE, class_name="Chrome_RenderWidgetHostHWND"))

    proc_full = RecordingProc()
    uia_full = SequenceUiaClient([populated, empty_web])
    _patch_win32_window(monkeypatch, proc_full)
    drv_full = _wire_driver(tmp_path / "full", "auto", proc_full, uia_full)

    drv_full.get_screen()
    drv_full.get_screen()  # karar ilk hedef ekranda verildi; sonraki boş ekran yeniden başlatmaz
    assert proc_full.killed == 0
    assert proc_full.launches == []
    assert drv_full.drain_notices() == []

    # WEBVIEW olmayan pencere (0 etkileşimli öğe olsa bile) yeniden başlatılmaz.
    non_web = _tree(_node(CT_PANE, class_name="CanvasWindow"))
    proc_plain = RecordingProc()
    uia_plain = SequenceUiaClient([non_web])
    _patch_win32_window(monkeypatch, proc_plain)
    drv_plain = _wire_driver(tmp_path / "plain", "auto", proc_plain, uia_plain)

    drv_plain.get_screen()
    assert proc_plain.killed == 0
    assert proc_plain.launches == []
    assert drv_plain.drain_notices() == []


def test_auto_waits_for_web_content_before_deciding(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """(W9) İlk ekran yerel bir pencereyse (giriş, ayar) karar verilmez; boş web içeriği sonra görülünce
    uygulama bir kez bayrakla yeniden başlatılır."""
    native = _tree(_node(CT_BUTTON, name="Tamam", patterns=frozenset({"invoke"})))
    empty_web = _tree(_node(CT_PANE, class_name="Chrome_RenderWidgetHostHWND"))
    proc = RecordingProc()
    _patch_win32_window(monkeypatch, proc)
    drv = _wire_driver(tmp_path, "auto", proc, SequenceUiaClient([native, empty_web, empty_web, empty_web]))
    drv.get_screen()
    assert proc.killed == 0
    drv.get_screen()
    assert proc.killed == 1
    assert [n["reason"] for n in drv.drain_notices() if n["name"] == "chromium_accessibility"] == [
        "empty_web_tree"
    ]


def test_never_does_nothing_on_launch_and_empty_web_tree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    empty_web = _tree(_node(CT_PANE, class_name="Chrome_RenderWidgetHostHWND"))
    proc = RecordingProc()
    uia = SequenceUiaClient([empty_web])
    _patch_win32_window(monkeypatch, proc)
    drv = _wire_driver(tmp_path, "never", proc, uia)

    drv.launch()
    drv.get_screen()

    assert proc.killed == 0
    assert proc.launches == [((), None)]
    assert drv._extra_launch_args == ()
    assert drv._extra_env == {}
    assert drv.drain_notices() == []


def test_w8_surface_relaunch_with_keeps_percent1_argument_intact(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sample = (tmp_path / "ornek.aegisnote").resolve()
    sample.write_text("{}", encoding="utf-8")
    plain = (tmp_path / "duz.bin").resolve()
    plain.write_bytes(b"\x00")

    proc = RecordingProc()
    uia = SequenceUiaClient([_tree()])
    _patch_win32_window(monkeypatch, proc)
    ep = EntryPoints(
        schemes=("aegisnotes",),
        file_types=(".aegisnote",),
        commands={
            "aegisnotes": r'"C:\App\webapp.exe" --uri "%1"',
            ".aegisnote": r'"C:\App\webapp.exe" --open "%1"',
        },
    )
    drv = _wire_driver(tmp_path, "always", proc, uia, ep=ep)

    r_uri = drv.perform(
        Action(
            action_id="u1",
            type=ActionType.OPEN_DEEP_LINK,
            payload="aegisnotes://open/",
            params={"pad": 3, "settle_ms": 100},
            origin="static",
        )
    )
    assert r_uri.ok
    assert proc.launches[-1] == (
        (driver_mod.CHROMIUM_A11Y_FLAG, "--uri", "aegisnotes://open/AAA"),
        {driver_mod.WEBVIEW2_ARGS_ENV: driver_mod.CHROMIUM_A11Y_FLAG},
    )

    r_file = drv.perform(
        Action(
            action_id="f1",
            type=ActionType.START_COMPONENT,
            params={"kind": "file", "file": str(sample), "settle_ms": 100},
            origin="static",
        )
    )
    assert r_file.ok
    assert proc.launches[-1] == (
        (driver_mod.CHROMIUM_A11Y_FLAG, "--open", str(sample)),
        {driver_mod.WEBVIEW2_ARGS_ENV: driver_mod.CHROMIUM_A11Y_FLAG},
    )

    r_plain = drv.perform(
        Action(
            action_id="f2",
            type=ActionType.START_COMPONENT,
            params={"kind": "file", "file": str(plain), "settle_ms": 100},
            origin="static",
        )
    )
    assert r_plain.ok
    assert proc.launches[-1] == (
        (driver_mod.CHROMIUM_A11Y_FLAG, str(plain)),
        {driver_mod.WEBVIEW2_ARGS_ENV: driver_mod.CHROMIUM_A11Y_FLAG},
    )
