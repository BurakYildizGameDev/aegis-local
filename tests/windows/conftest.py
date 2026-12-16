from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

import pytest

pytestmark = [pytest.mark.windows, pytest.mark.skipif(sys.platform != "win32", reason="yalnızca Windows")]


@pytest.fixture(autouse=True)
def clean_target_state():
    for base in (os.environ.get("LOCALAPPDATA"), os.environ.get("APPDATA")):
        if base:
            shutil.rmtree(Path(base) / "AegisTargetWin", ignore_errors=True)


@pytest.fixture
def target_dir() -> Path:
    value = os.environ.get("AEGIS_WIN_TARGET")
    if not value or not Path(value).is_dir():
        pytest.skip("AEGIS_WIN_TARGET taşınabilir uygulama klasörü gerekli")
    return Path(value)


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item: pytest.Item, call: pytest.CallInfo[object]):
    del item
    outcome = yield
    rep = outcome.get_result()
    if rep.when != "call" or not rep.failed:
        return
    try:
        from aegis.drivers.windows import win32

        if not win32.IS_WINDOWS:
            return
        fg = win32.foreground_window()
        fg_info = win32.window_info(fg) if fg else None
        lines = [f"foreground hwnd={fg} info={fg_info}"]
        for w in win32.enum_top_windows():
            lines.append(
                f"  hwnd={w.hwnd} pid={w.pid} proc={w.process_name!r} "
                f"cls={w.class_name!r} title={w.title!r} min={w.minimized}"
            )
        rep.sections.append(("windows-diag", "\n".join(lines)))
    except Exception as exc:  # tanılama hatası test raporunu bozmamalı
        rep.sections.append(("windows-diag", f"tanılama okunamadı: {exc}"))
