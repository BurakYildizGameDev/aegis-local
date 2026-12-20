"""stress_win32.py birim testleri (ctypes DLL çağrısı yapmadan saf yardımcılar ve sabitler)."""

from __future__ import annotations

import ctypes

import pytest

from aegis.core.errors import DriverError
from aegis.drivers.windows import process, stress_win32, win32
from aegis.drivers.windows.process import ProcInfo


def test_importable_and_requires_windows_when_non_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    api = stress_win32.WinStressApi()
    monkeypatch.setattr(win32, "IS_WINDOWS", False)
    with pytest.raises(DriverError, match="Windows"):
        api.show_window(1, "min")
    with pytest.raises(DriverError, match="Windows"):
        api.create_job()
    with pytest.raises(DriverError, match="Windows"):
        api.clipboard_formats()


def test_make_wparam_and_rect_helpers() -> None:
    assert stress_win32.make_wparam(96, 96) == (96 << 16) | 96
    assert stress_win32.make_wparam(144, 144) == 0x00900090
    assert stress_win32.make_wparam(0x1234, 0xABCD) == 0xABCD1234
    assert stress_win32.make_wparam(0x10001, 0x20002) == 0x00020001

    assert stress_win32.ltrb_to_xywh(10, 20, 310, 220) == (10, 20, 300, 200)
    rect = stress_win32.rect_from_xywh((10, 20, 300, 200))
    assert (rect.left, rect.top, rect.right, rect.bottom) == (10, 20, 310, 220)


def test_win32_flag_constants() -> None:
    assert (stress_win32.SW_MAXIMIZE, stress_win32.SW_MINIMIZE, stress_win32.SW_RESTORE) == (3, 6, 9)
    assert stress_win32.SHOW_COMMANDS == {"min": 6, "max": 3, "restore": 9}
    assert (stress_win32.SWP_NOZORDER, stress_win32.SWP_NOACTIVATE) == (0x0004, 0x0010)
    assert stress_win32.MONITOR_DEFAULTTONEAREST == 2
    assert (
        stress_win32.WM_DPICHANGED,
        stress_win32.WM_SETTINGCHANGE,
        stress_win32.HWND_BROADCAST,
        stress_win32.SMTO_ABORTIFHUNG,
    ) == (0x02E0, 0x001A, 0xFFFF, 2)
    assert (stress_win32.CF_UNICODETEXT, stress_win32.GMEM_MOVEABLE) == (13, 2)
    assert (
        stress_win32.PROCESS_TERMINATE,
        stress_win32.PROCESS_VM_READ,
        stress_win32.PROCESS_SET_QUOTA,
        stress_win32.PROCESS_QUERY_LIMITED_INFORMATION,
    ) == (0x0001, 0x0010, 0x0100, 0x1000)
    assert stress_win32.JOB_OBJECT_EXTENDED_LIMIT_INFORMATION_CLASS == 9
    assert stress_win32.JOB_OBJECT_LIMIT_PROCESS_MEMORY == 0x100
    assert stress_win32.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE == 0x2000


def test_job_memory_limit_struct_fields_and_no_kill_on_close() -> None:
    limit = 64 * 1024 * 1024
    info = stress_win32.build_job_memory_limit_info(limit)
    assert info.BasicLimitInformation.LimitFlags == stress_win32.JOB_OBJECT_LIMIT_PROCESS_MEMORY
    assert (info.BasicLimitInformation.LimitFlags & stress_win32.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE) == 0
    assert info.ProcessMemoryLimit == limit
    assert info.JobMemoryLimit == 0

    cleared = stress_win32.build_job_memory_limit_info(None)
    assert cleared.BasicLimitInformation.LimitFlags == 0
    assert cleared.ProcessMemoryLimit == 0

    basic_fields = [name for name, _ in stress_win32.JOBOBJECT_BASIC_LIMIT_INFORMATION._fields_]
    ext_fields = [name for name, _ in stress_win32.JOBOBJECT_EXTENDED_LIMIT_INFORMATION._fields_]
    mem_fields = [name for name, _ in stress_win32.PROCESS_MEMORY_COUNTERS_EX._fields_]
    mon_fields = [name for name, _ in stress_win32.MONITORINFO._fields_]
    assert "LimitFlags" in basic_fields
    assert "BasicLimitInformation" in ext_fields
    assert "ProcessMemoryLimit" in ext_fields
    assert "PrivateUsage" in mem_fields
    assert "rcWork" in mon_fields

    ptr_size = ctypes.sizeof(ctypes.c_void_p)
    expected_mem = 80 if ptr_size == 8 else 44
    expected_job = 144 if ptr_size == 8 else 112
    assert ctypes.sizeof(stress_win32.MONITORINFO) == 40
    assert ctypes.sizeof(stress_win32.PROCESS_MEMORY_COUNTERS_EX) == expected_mem
    assert ctypes.sizeof(stress_win32.JOBOBJECT_EXTENDED_LIMIT_INFORMATION) == expected_job


def test_normalize_exe_path_and_pids_of(monkeypatch: pytest.MonkeyPatch) -> None:
    norm = stress_win32.normalize_exe_path
    assert norm(r"C:\Apps\Demo.EXE") == norm("c:/apps/demo.exe")
    assert norm("") == ""

    fake_procs = [
        ProcInfo(10, 1, r"C:\Apps\Demo.EXE", "Demo.EXE"),
        ProcInfo(20, 1, r"c:\apps\demo.exe", "demo.exe"),
        ProcInfo(30, 1, r"C:\Other\other.exe", "other.exe"),
        ProcInfo(40, 1, "", "System"),
    ]
    monkeypatch.setattr(process, "_processes", lambda *_args, **_kwargs: fake_procs)
    api = stress_win32.WinStressApi()
    assert api.pids_of(r"C:\APPS\demo.exe") == {10, 20}
    assert api.pids_of("") == set()
