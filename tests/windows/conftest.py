from __future__ import annotations

import contextlib
import os
import shutil
import sys
from pathlib import Path

import pytest

pytestmark = [pytest.mark.windows, pytest.mark.skipif(sys.platform != "win32", reason="yalnızca Windows")]


def _clear_target_registry() -> None:
    """Hedef uygulamanın HKCU anahtarını siler (yalnızca GitHub Windows makinelerinde, `-m windows`)."""
    import winreg

    with contextlib.suppress(FileNotFoundError):
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, r"Software\AegisTargetWin")


@pytest.fixture(autouse=True)
def clean_target_state():
    for base in (os.environ.get("LOCALAPPDATA"), os.environ.get("APPDATA")):
        if base:
            shutil.rmtree(Path(base) / "AegisTargetWin", ignore_errors=True)
    if sys.platform == "win32":
        _clear_target_registry()


@pytest.fixture
def target_dir() -> Path:
    value = os.environ.get("AEGIS_WIN_TARGET")
    if not value or not Path(value).is_dir():
        pytest.skip("AEGIS_WIN_TARGET taşınabilir uygulama klasörü gerekli")
    return Path(value)


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item: pytest.Item, call: pytest.CallInfo[object]):
    outcome = yield
    rep = outcome.get_result()
    if rep.when != "call" or not rep.failed:
        return
    try:
        from aegis.drivers.windows import win32

        if not win32.IS_WINDOWS:
            return
        import psutil

        err_lines = (rep.longreprtext or "").splitlines()[-8:]
        lines = [f"[windows-diag] FAILED {item.nodeid}"]
        lines.extend(f"  err: {line}" for line in err_lines)
        fg = win32.foreground_window()
        fg_info = win32.window_info(fg) if fg else None
        if fg_info is not None:
            exstyle = 0
            try:
                user = win32._user()
                exstyle = int(user.GetWindowLongW(fg, -20)) & 0xFFFFFFFF
            except Exception:
                exstyle = 0
            try:
                cmdline = psutil.Process(fg_info.pid).cmdline()
            except Exception:
                cmdline = []
            elevated = win32.process_elevated(fg_info.pid)
            pkg = win32.package_family_name(fg_info.pid)
            lines.append(
                f"  fg: hwnd={fg_info.hwnd} pid={fg_info.pid} proc={fg_info.process_name!r} "
                f"cls={fg_info.class_name!r} title={fg_info.title!r} rect={fg_info.rect} "
                f"elevated={elevated} pkg={pkg!r} exstyle=0x{exstyle:08X} cmdline={cmdline!r}"
            )
        else:
            lines.append(f"  fg: hwnd={fg} info=None")
        for w in win32.enum_top_windows():
            lines.append(
                f"  win: hwnd={w.hwnd} pid={w.pid} proc={w.process_name!r} cls={w.class_name!r} "
                f"title={w.title!r} rect={w.rect} min={w.minimized} owner={w.owner}"
            )
        dump = "\n".join(lines)
        print(dump, file=sys.__stderr__, flush=True)
        rep.sections.append(("windows-diag", dump))
    except Exception as exc:  # tanılama hatası test raporunu bozmamalı
        msg = f"[windows-diag] tanılama okunamadı: {exc}"
        print(msg, file=sys.__stderr__, flush=True)
        rep.sections.append(("windows-diag", msg))
