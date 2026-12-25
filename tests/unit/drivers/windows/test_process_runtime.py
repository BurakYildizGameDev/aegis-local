"""AppProcess çalışma zamanı birim testleri."""

from __future__ import annotations

import os
import subprocess
import sys
import threading
from contextlib import suppress
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import psutil
import pytest

from aegis.core.errors import ConfigError, DriverError, InstallFailed
from aegis.drivers.windows import process as proc_mod
from aegis.drivers.windows import win32
from aegis.drivers.windows.process import AppProcess, LaunchPlan, ProcInfo
from aegis.drivers.windows.types import WindowInfo


def _fake_entry(
    pid: int, ppid: int = 0, exe: str = "", name: str = "", *, error: Exception | None = None
) -> Any:
    class Entry:
        @property
        def info(self) -> dict[str, Any]:
            if error is not None:
                raise error
            return {"pid": pid, "ppid": ppid, "exe": exe, "name": name}

    return Entry()


def _portable_plan(tmp_path: Path) -> LaunchPlan:
    src = tmp_path / "src_app"
    src.mkdir(exist_ok=True)
    exe = src / "demo.exe"
    exe.touch()
    (src / "data.txt").write_text("orijinal", encoding="utf-8")
    return LaunchPlan("portable", src, "demo.exe", exe, None, "demo", None)


def _installed_proc(exe: Path, work: Path) -> AppProcess:
    return AppProcess(LaunchPlan("installed", exe, None, exe, None, exe.stem, None), work)


def test_prepare_portable_copies_replaces_and_installed_noop(tmp_path: Path) -> None:
    plan = _portable_plan(tmp_path)
    work = tmp_path / "work"
    stale = work / "app"
    stale.mkdir(parents=True)
    (stale / "eski.txt").write_text("silinmeli", encoding="utf-8")

    proc = AppProcess(plan, work)
    proc.prepare()
    assert proc.plan.exe == (work / "app" / "demo.exe").resolve()
    assert (work / "app" / "demo.exe").is_file()
    assert (work / "app" / "data.txt").read_text(encoding="utf-8") == "orijinal"
    assert not (work / "app" / "eski.txt").exists()

    inst_exe = tmp_path / "installed.exe"
    inst_exe.touch()
    _installed_proc(inst_exe, tmp_path / "work2").prepare()
    assert not (tmp_path / "work2" / "app").exists()


def test_preexisting_matches_exe_or_package_and_skips_psutil_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    exe = tmp_path / "demo.exe"
    exe.touch()
    proc = _installed_proc(exe, tmp_path / "work")

    entries = [
        _fake_entry(10, 1, str(exe.resolve()).upper(), "demo.exe"),
        _fake_entry(11, 1, str(tmp_path / "other.exe"), "other.exe"),
        _fake_entry(12, error=psutil.AccessDenied(12)),
        _fake_entry(13, error=psutil.NoSuchProcess(13)),
        _fake_entry(14, error=psutil.ZombieProcess(14)),
    ]
    monkeypatch.setattr(proc_mod.psutil, "process_iter", lambda attrs: entries)
    assert proc.preexisting() == [10]

    # AUMID planında IS_WINDOWS=True iken package_family_name eşleşmesi kontrol edilir.
    monkeypatch.setattr(proc_mod, "IS_WINDOWS", True)
    monkeypatch.setattr(win32, "package_family_name", lambda pid: "Pkg_1" if pid == 21 else None)
    aumid_plan = LaunchPlan("aumid", tmp_path, None, None, "Pkg_1!App", "Pkg", "Pkg_1")
    aumid_entries = [_fake_entry(21, 1, "", "PkgHost.exe"), _fake_entry(22, 1, "", "Other.exe")]
    monkeypatch.setattr(proc_mod.psutil, "process_iter", lambda attrs: aumid_entries)
    assert AppProcess(aumid_plan, tmp_path / "work").preexisting() == [21]


def test_launch_exe_requires_windows_sets_pid_and_handles_oserror(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    exe = tmp_path / "app" / "demo.exe"
    exe.parent.mkdir()
    exe.touch()
    proc = _installed_proc(exe, tmp_path / "work")

    monkeypatch.setattr(win32, "IS_WINDOWS", False)
    with pytest.raises(DriverError, match="yalnızca Windows"):
        proc.launch()

    monkeypatch.setattr(win32, "IS_WINDOWS", True)
    broken = AppProcess(LaunchPlan("installed", exe, None, None, None, "demo", None), tmp_path / "work")
    with pytest.raises(DriverError, match="exe yok"):
        broken.launch()

    popen_calls: list[tuple[list[str], Path | None, bool]] = []

    class FakePopen:
        pid = 4321

        def wait(self) -> int:
            return 0xC0000005  # çıkış izleyicisi hemen durur

        def __init__(self, cmd: list[str], cwd: Path | None = None, shell: bool = True) -> None:
            popen_calls.append((cmd, cwd, shell))

        def poll(self) -> int | None:
            return None

    monkeypatch.setattr(proc_mod.subprocess, "Popen", FakePopen)
    pid = proc.launch(["--flag"])
    assert pid == 4321
    assert proc._root_pids == {4321}
    assert popen_calls == [([str(exe), "--flag"], exe.parent, False)]

    def fail_popen(*args: Any, **kwargs: Any) -> Any:
        raise OSError("dosya bozuk")

    monkeypatch.setattr(proc_mod.subprocess, "Popen", fail_popen)
    with pytest.raises(InstallFailed, match="başlatılamadı"):
        proc.launch()


def test_launch_aumid_uses_local_server_three_args_and_reports_hresult(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan = LaunchPlan("aumid", tmp_path, None, None, "Pkg_1!App", "Pkg", "Pkg_1")
    proc = AppProcess(plan, tmp_path / "work")
    calls: list[tuple[Any, ...]] = []

    class FakeManager:
        def __init__(self, *, error: Exception | None = None) -> None:
            self._error = error

        def ActivateApplication(self, aumid: str, arguments: str | None, options: int) -> int:
            calls.append(("activate", aumid, arguments, options))
            if self._error is not None:
                raise self._error
            return 7788

    state: dict[str, Any] = {"manager": FakeManager()}

    def fake_commethod(argflags: Any, restype: Any, name: str, *args: Any) -> tuple[Any, ...]:
        return (argflags, restype, name, args)

    class FakeIUnknown:
        pass

    def fake_co_create(clsid: Any, *, interface: Any, clsctx: int) -> Any:
        calls.append(("create", str(clsid), interface._iid_, clsctx))
        return state["manager"]

    fake_comtypes = SimpleNamespace(
        COINIT_MULTITHREADED=0,
        CLSCTX_LOCAL_SERVER=4,
        COMMETHOD=fake_commethod,
        GUID=lambda s: s,
        HRESULT=int,
        POINTER=lambda t: t,
        IUnknown=FakeIUnknown,
        CoInitializeEx=lambda flag: calls.append(("init", flag)),
        CoUninitialize=lambda: calls.append(("uninit",)),
        CoCreateInstance=fake_co_create,
    )
    monkeypatch.setitem(sys.modules, "comtypes", fake_comtypes)
    monkeypatch.setattr(win32, "IS_WINDOWS", True)

    pid = proc.launch(["--hello"])
    assert pid == 7788
    assert proc._root_pids == {7788}
    assert (
        "create",
        "{45BA127D-10A8-46EA-8AB7-56EA9078943C}",
        "{2E941141-7F97-4756-BA1D-9DECDE894A3D}",
        4,
    ) in calls
    assert ("activate", "Pkg_1!App", "--hello", 0) in calls
    assert calls[0] == ("init", 0)
    assert calls[-1] == ("uninit",)

    class ComFailure(Exception):
        def __init__(self, msg: str, hresult: int) -> None:
            super().__init__(msg)
            self.hresult = hresult

    calls.clear()
    state["manager"] = FakeManager(error=ComFailure("erisim", -2147024891))
    with pytest.raises(InstallFailed, match=r"HRESULT 0x80070005"):
        proc.launch()
    assert calls[-1] == ("uninit",)


def test_pids_alive_and_exit_code(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    exe = tmp_path / "app" / "demo.exe"
    exe.parent.mkdir()
    exe.touch()
    proc = _installed_proc(exe, tmp_path / "work")
    assert proc.exit_code() is None
    assert proc.alive() is False

    proc._root_pids = {100}
    proc._popen = SimpleNamespace(poll=lambda: 7)  # type: ignore[assignment]
    entries = [
        _fake_entry(100, 1, str(exe), "demo.exe"),
        _fake_entry(101, 100, str(tmp_path / "other" / "child.exe"), "child.exe"),
        _fake_entry(102, 1, str(exe.parent / "helper.exe"), "helper.exe"),
        _fake_entry(999, 1, str(tmp_path / "other" / "unrelated.exe"), "unrelated.exe"),
    ]
    monkeypatch.setattr(proc_mod.psutil, "process_iter", lambda attrs: entries)

    # (W9) Kök yaşarken klasör dışındaki alt süreç (101) başka bir uygulamadır (açılan tarayıcı gibi).
    assert proc.pids() == {100, 102}
    assert proc.alive() is True
    assert proc.exit_code() == 7


def test_windows_and_wait_window(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    exe = tmp_path / "demo.exe"
    exe.touch()
    proc = _installed_proc(exe, tmp_path / "work")
    proc._root_pids = {50}

    monkeypatch.setattr(win32, "IS_WINDOWS", False)
    with pytest.raises(DriverError, match="yalnızca Windows"):
        proc.windows()

    monkeypatch.setattr(win32, "IS_WINDOWS", True)
    owned = WindowInfo(1, 50, "demo.exe", "Form", "Ana", (0, 0, 100, 100))
    uwp = WindowInfo(
        2,
        10,
        "ApplicationFrameHost.exe",
        "ApplicationFrameWindow",
        "UWP",
        (0, 0, 100, 100),
        child_classes=(("Windows.UI.Core.CoreWindow", 50),),
    )
    foreign = WindowInfo(3, 999, "other.exe", "Other", "Other", (0, 0, 100, 100))

    # Kök süreç yaşıyor olmalı: ölmüş pid'ler kümeye girmez.
    monkeypatch.setattr(
        proc_mod, "_processes", lambda family, name: [proc_mod.ProcInfo(50, 1, str(exe), "demo.exe")]
    )
    monkeypatch.setattr(win32, "enum_top_windows", lambda: [foreign, owned, uwp])
    assert proc.windows() == [owned, uwp]

    clock = {"t": 0.0}
    monkeypatch.setattr(proc_mod.time, "monotonic", lambda: clock["t"])
    monkeypatch.setattr(proc_mod.time, "sleep", lambda dt: clock.update(t=clock["t"] + dt))
    polls = iter([[], [owned]])
    monkeypatch.setattr(proc, "windows", lambda: next(polls, []))
    assert proc.wait_window(1.0) == owned

    clock["t"] = 0.0
    monkeypatch.setattr(proc, "windows", lambda: [])
    assert proc.wait_window(0.25) is None


def test_kill_terminates_only_cluster_and_kills_survivors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    exe = tmp_path / "app" / "demo.exe"
    exe.parent.mkdir()
    exe.touch()
    proc = _installed_proc(exe, tmp_path / "work")
    proc._root_pids = {101}

    terminated: list[int] = []
    force_killed: list[int] = []

    class FakePsProc:
        def __init__(self, pid: int) -> None:
            self.pid = pid

        def terminate(self) -> None:
            if self.pid == 102:
                raise psutil.NoSuchProcess(self.pid)
            terminated.append(self.pid)

        def kill(self) -> None:
            if self.pid == 103:
                raise psutil.AccessDenied(self.pid)
            force_killed.append(self.pid)

    monkeypatch.setattr(proc_mod.psutil, "Process", FakePsProc)
    clock = {"t": 0.0}
    monkeypatch.setattr(proc_mod.time, "monotonic", lambda: clock["t"])
    monkeypatch.setattr(proc_mod.time, "sleep", lambda dt: clock.update(t=clock["t"] + dt))

    # Durum 1: grace süresi dolduğunda kalan küme süreçleri zorla öldürülür; küme dışı PID dokunulmaz.
    entries = [
        _fake_entry(101, 1, str(exe), "demo.exe"),
        _fake_entry(103, 101, str(exe.parent / "child.exe"), "child.exe"),
        _fake_entry(999, 1, str(tmp_path / "unrelated.exe"), "unrelated.exe"),
    ]
    monkeypatch.setattr(proc_mod.psutil, "process_iter", lambda attrs: entries)
    proc.kill(grace_s=0.2)
    assert terminated == [101, 103]
    assert force_killed == [101]
    assert 999 not in terminated
    assert 999 not in force_killed

    # Durum 2: süreçler zarif kapanırsa force kill çağrılmaz.
    terminated.clear()
    force_killed.clear()
    pid_seq = iter([{101, 102}, set()])
    monkeypatch.setattr(proc, "pids", lambda: next(pid_seq, set()))
    proc.kill(grace_s=1.0)
    assert terminated == [101]
    assert force_killed == []


def test_reinstall_clear_data_and_remove_copy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    plan = _portable_plan(tmp_path)
    work = tmp_path / "work"
    proc = AppProcess(plan, work)
    proc.prepare()
    (work / "app" / "data.txt").write_text("kirli", encoding="utf-8")

    killed: list[bool] = []
    monkeypatch.setattr(proc, "kill", lambda: killed.append(True))
    proc.reinstall()
    assert killed == [True]
    assert (work / "app" / "data.txt").read_text(encoding="utf-8") == "orijinal"

    # clear_data var olan dosya ve dizini siler, olmayanı atlar.
    f = tmp_path / "cache.bin"
    f.write_bytes(b"123")
    d = tmp_path / "appdata"
    d.mkdir()
    (d / "nested.txt").write_text("x", encoding="utf-8")
    removed = proc.clear_data([f, d, tmp_path / "missing"])
    assert removed == [f, d]
    assert not f.exists()
    assert not d.exists()

    proc.remove_copy()
    assert not (work / "app").exists()

    # work_dir dışına çözülen kopya yolu DriverError fırlatır.
    outside = tmp_path / "outside"
    orig_resolve = Path.resolve

    def fake_resolve(self: Path, strict: bool = False) -> Path:
        if self.name == "app" and self.parent == proc.work_dir:
            return outside
        return orig_resolve(self, strict=strict)

    monkeypatch.setattr(Path, "resolve", fake_resolve)
    with pytest.raises(DriverError, match="çalışma klasörü dışında"):
        proc.remove_copy()

    # Taşınabilir olmayan planda reinstall ve remove_copy reddedilir.
    exe = tmp_path / "inst.exe"
    exe.touch()
    inst = _installed_proc(exe, work)
    with pytest.raises(DriverError, match="taşınabilir"):
        inst.reinstall()
    with pytest.raises(DriverError, match="taşınabilir"):
        inst.remove_copy()


def test_prepare_rejects_oversized_and_symlink_portable_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app_dir = tmp_path / "src_app"
    app_dir.mkdir()
    (app_dir / "demo.exe").write_bytes(b"MZ")
    (app_dir / "payload.bin").write_bytes(b"0123456789abcdef0123")

    plan = LaunchPlan("portable", app_dir, "demo.exe", app_dir / "demo.exe", None, "demo", None)
    work = tmp_path / "work"
    proc = AppProcess(plan, work)

    monkeypatch.setattr(proc_mod, "MAX_PORTABLE_COPY_BYTES", 16)
    with pytest.raises(ConfigError, match="sınırını aşıyor"):
        proc.prepare()
    assert not (work / "app").exists()

    monkeypatch.setattr(proc_mod, "MAX_PORTABLE_COPY_BYTES", 2 * 1024 * 1024 * 1024)
    flagged = app_dir / "payload.bin"
    orig_islink = os.path.islink
    monkeypatch.setattr(proc_mod.os.path, "islink", lambda p: Path(p) == flagged or orig_islink(p))
    with pytest.raises(ConfigError, match="bağlantı içeremez"):
        proc.prepare()
    assert not (work / "app").exists()


@pytest.mark.skipif(not win32.IS_WINDOWS, reason="junction yalnızca Windows'ta")
def test_prepare_rejects_windows_junction(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("secret", encoding="utf-8")

    app_dir = tmp_path / "src_app"
    app_dir.mkdir()
    (app_dir / "demo.exe").write_bytes(b"MZ")
    link = app_dir / "escape"
    subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(outside)], check=True)
    work = tmp_path / "work"
    proc = AppProcess(
        LaunchPlan("portable", app_dir, "demo.exe", app_dir / "demo.exe", None, "demo", None),
        work,
    )
    try:
        with pytest.raises(ConfigError, match="bağlantı içeremez"):
            proc.prepare()
        assert not (work / "app").exists()
    finally:
        with suppress(OSError):
            link.rmdir()


def _handoff_proc(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    codes: dict[int, int | None],
    windowless: tuple[int, ...] = (),
    images: dict[int, str] | None = None,
) -> tuple[AppProcess, list[int], list[int]]:
    """Kök süreç 100; `codes` pid → çıkış kodu (None: yaşıyor). `windowless` dışındakilerin penceresi var."""
    exe = tmp_path / "demo.exe"
    exe.touch()
    proc = _installed_proc(exe, tmp_path / "work")
    opened: list[int] = []
    closed: list[int] = []

    def alive() -> list[int]:
        return [pid for pid, code in codes.items() if code is None]

    def open_process(pid: int) -> int:
        opened.append(pid)
        return pid * 10

    monkeypatch.setattr(proc_mod, "IS_WINDOWS", True)
    monkeypatch.setattr(win32, "IS_WINDOWS", True)
    monkeypatch.setattr(
        proc_mod.psutil,
        "process_iter",
        lambda attrs: [
            _fake_entry(pid, 1, str(exe.resolve().with_name((images or {}).get(pid, exe.name))), "x")
            for pid in alive()
        ],
    )
    monkeypatch.setattr(
        win32,
        "enum_top_windows",
        lambda: [SimpleNamespace(pid=pid) for pid in (999, *alive()) if pid not in windowless],
    )
    monkeypatch.setattr(win32, "open_process", open_process)
    monkeypatch.setattr(win32, "process_exit_code", lambda handle: codes[handle // 10])
    monkeypatch.setattr(win32, "close_process", closed.append)
    proc._popen = SimpleNamespace(pid=100, poll=lambda: codes[100])  # type: ignore[assignment]
    proc._root_pids = {100}
    return proc, opened, closed


def test_exit_code_follows_app_that_restarts_itself(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    codes: dict[int, int | None] = {100: None, 200: None}
    proc, opened, closed = _handoff_proc(tmp_path, monkeypatch, codes)
    proc.pids()
    assert (opened, proc.successor_pid) == ([], None)  # ilk süreç yaşıyor

    codes[100] = 0
    assert proc.pids() == {200}
    proc.pids()
    assert (opened, proc.successor_pid, proc.exit_code()) == ([200], 200, None)

    codes |= {200: 0, 300: None}  # ikinci kez yeniden başladı
    proc.pids()
    assert (opened, closed, proc.successor_pid) == ([200, 300], [2000], 300)

    codes[300] = 0xC0000005
    assert proc.pids() == set()
    assert proc.exit_code() == 0xC0000005

    proc._set_root(400)  # yeni başlatma eskiyi unutur
    assert (closed, proc.successor_pid) == ([2000, 3000], None)


def test_crash_code_is_kept_when_crash_reporter_window_opens(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    codes: dict[int, int | None] = {100: 0xC0000005, 200: None}
    proc, opened, _ = _handoff_proc(tmp_path, monkeypatch, codes)
    proc.pids()
    codes[200] = 0
    assert proc.pids() == set()
    assert (opened, proc.exit_code()) == ([], 0xC0000005)


@pytest.mark.skipif(sys.platform != "win32", reason="yalnızca Windows")
def test_process_exit_code_is_read_after_the_process_is_gone() -> None:
    child = subprocess.Popen(
        [sys.executable, "-c", "import sys, os; sys.stdin.read(); os._exit(3221225477 - 2**32)"],
        stdin=subprocess.PIPE,
    )
    handle = win32.open_process(child.pid)
    assert handle is not None
    try:
        assert win32.process_exit_code(handle) is None
        child.communicate(b"")
        assert win32.process_exit_code(handle) == child.returncode == 0xC0000005
    finally:
        win32.close_process(handle)


def test_restarted_app_that_crashes_before_its_window_is_found(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    codes: dict[int, int | None] = {100: 0, 200: None}
    proc, opened, closed = _handoff_proc(tmp_path, monkeypatch, codes, windowless=(200,))
    proc._own_window_seen = True
    proc.pids()
    proc.pids()
    assert (opened, proc.exit_code(), proc.successor_pid) == ([200], 0, None)
    codes[200] = 0xE0434352
    assert proc.pids() == set()
    assert (proc.exit_code(), proc.successor_pid) == (0xE0434352, 200)
    assert proc.exit_code() == 0xE0434352
    proc._set_root(400)
    assert closed == [2000]


@pytest.mark.parametrize(
    ("own_window_seen", "code", "expected"),
    [(True, 0xC0000005, 0), (False, 0xC0000005, 0xC0000005), (False, 5, 0)],
)
def test_windowless_helper_counts_only_when_the_first_program_was_a_launcher(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, own_window_seen: bool, code: int, expected: int
) -> None:
    codes: dict[int, int | None] = {100: 0, 200: None}
    proc, _, _ = _handoff_proc(tmp_path, monkeypatch, codes, windowless=(200,), images={200: "helper.exe"})
    proc._own_window_seen = own_window_seen
    proc.pids()
    codes[200] = code
    proc.pids()
    assert proc.exit_code() == expected


def test_windowless_handles_are_closed_when_a_window_appears(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    codes: dict[int, int | None] = {100: 0, 200: None}
    proc, _, closed = _handoff_proc(tmp_path, monkeypatch, codes, windowless=(200,))
    proc.pids()
    monkeypatch.setattr(win32, "enum_top_windows", lambda: [SimpleNamespace(pid=200)])
    proc.pids()
    assert (closed, proc.successor_pid, proc._windowless) == ([2000], 200, {})


@pytest.mark.parametrize(("age_s", "expected"), [(0.5, 0xE0434352), (60.0, 0)])
def test_exit_watch_catches_a_restart_that_crashes_between_two_polls(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, age_s: float, expected: int
) -> None:
    """Yoklama hiç yapılmadan açılıp çöken süreç bulunur; baştan beri çalışan yardımcı sayılmaz."""
    codes: dict[int, int | None] = {100: 0, 200: None}
    proc, opened, _ = _handoff_proc(tmp_path, monkeypatch, codes, windowless=(200,))
    proc._own_window_seen = True
    exe = proc.plan.exe
    assert exe is not None
    created = proc_mod.time.time() - age_s
    monkeypatch.setattr(
        proc_mod, "_processes", lambda *_: [ProcInfo(200, 100, str(exe.resolve()), "demo.exe", None, created)]
    )
    popen = SimpleNamespace(pid=100, poll=lambda: 0, wait=lambda: 0)
    proc._popen = popen  # type: ignore[assignment]
    proc._exit_watch = threading.Thread(target=proc._watch_exit, args=(popen,), daemon=True)
    proc._exit_watch.start()
    proc._exit_watch.join(5)
    codes[200] = 0xE0434352
    monkeypatch.setattr(proc_mod, "_processes", lambda *_: [])
    assert proc.pids() == set()
    assert proc.exit_code() == expected
    assert opened == ([200] if expected else [])
