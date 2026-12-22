"""Windows stres komutları için gerçek Win32 (`ctypes`) katmanı — ADR 0046 §4.

Modül Linux'ta da içe aktarılabilir: DLL yüklemesi ve Win32 çağrıları yalnızca Windows'ta ve tembel
olarak yapılır. Saf yardımcılar (`make_wparam`, dikdörtgen dönüşümleri, iş nesnesi bellek sınırı yapısı)
her platformda çalışır.
"""

from __future__ import annotations

import ctypes
import subprocess
import time
from collections.abc import Sequence
from contextlib import suppress
from ctypes import wintypes
from pathlib import PureWindowsPath
from typing import Any, Literal

from aegis.core.errors import DriverError
from aegis.drivers.windows import keys, process, win32

SW_MAXIMIZE = 3
SW_MINIMIZE = 6
SW_RESTORE = 9
SHOW_COMMANDS: dict[Literal["min", "max", "restore"], int] = {
    "min": SW_MINIMIZE,
    "max": SW_MAXIMIZE,
    "restore": SW_RESTORE,
}

SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
MONITOR_DEFAULTTONEAREST = 0x00000002

WM_DPICHANGED = 0x02E0
WM_SETTINGCHANGE = 0x001A
HWND_BROADCAST = 0xFFFF
SMTO_ABORTIFHUNG = 0x0002
DPI_MESSAGE_TIMEOUT_MS = 2000
DEFAULT_DPI = 96

CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002
CLIPBOARD_RETRY_COUNT = 5
CLIPBOARD_RETRY_SLEEP_S = 0.05

PROCESS_TERMINATE = 0x0001
PROCESS_VM_READ = 0x0010
PROCESS_SET_QUOTA = 0x0100
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000

JOB_OBJECT_EXTENDED_LIMIT_INFORMATION_CLASS = 9
JOB_OBJECT_LIMIT_PROCESS_MEMORY = 0x00000100
# İş nesnesi kapanınca hedef uygulama ölmesin diye bu bayrak ASLA ayarlanmaz (ADR 0046 §4).
JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000


class RECT(ctypes.Structure):
    left: int
    top: int
    right: int
    bottom: int
    _fields_ = [
        ("left", win32.WIN_LONG),
        ("top", win32.WIN_LONG),
        ("right", win32.WIN_LONG),
        ("bottom", win32.WIN_LONG),
    ]


class MONITORINFO(ctypes.Structure):
    cbSize: int
    rcMonitor: RECT
    rcWork: RECT
    dwFlags: int
    _fields_ = [
        ("cbSize", win32.WIN_DWORD),
        ("rcMonitor", RECT),
        ("rcWork", RECT),
        ("dwFlags", win32.WIN_DWORD),
    ]


class PROCESS_MEMORY_COUNTERS_EX(ctypes.Structure):
    cb: int
    PageFaultCount: int
    PeakWorkingSetSize: int
    WorkingSetSize: int
    QuotaPeakPagedPoolUsage: int
    QuotaPagedPoolUsage: int
    QuotaPeakNonPagedPoolUsage: int
    QuotaNonPagedPoolUsage: int
    PagefileUsage: int
    PeakPagefileUsage: int
    PrivateUsage: int
    _fields_ = [
        ("cb", win32.WIN_DWORD),
        ("PageFaultCount", win32.WIN_DWORD),
        ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
        ("PrivateUsage", ctypes.c_size_t),
    ]


class IO_COUNTERS(ctypes.Structure):
    _fields_ = [
        ("ReadOperationCount", ctypes.c_uint64),
        ("WriteOperationCount", ctypes.c_uint64),
        ("OtherOperationCount", ctypes.c_uint64),
        ("ReadTransferCount", ctypes.c_uint64),
        ("WriteTransferCount", ctypes.c_uint64),
        ("OtherTransferCount", ctypes.c_uint64),
    ]


class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
    PerProcessUserTimeLimit: int
    PerJobUserTimeLimit: int
    LimitFlags: int
    MinimumWorkingSetSize: int
    MaximumWorkingSetSize: int
    ActiveProcessLimit: int
    Affinity: int
    PriorityClass: int
    SchedulingClass: int
    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_int64),
        ("PerJobUserTimeLimit", ctypes.c_int64),
        ("LimitFlags", win32.WIN_DWORD),
        ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t),
        ("ActiveProcessLimit", win32.WIN_DWORD),
        ("Affinity", ctypes.c_size_t),
        ("PriorityClass", win32.WIN_DWORD),
        ("SchedulingClass", win32.WIN_DWORD),
    ]


class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
    BasicLimitInformation: JOBOBJECT_BASIC_LIMIT_INFORMATION
    IoInfo: IO_COUNTERS
    ProcessMemoryLimit: int
    JobMemoryLimit: int
    PeakProcessMemoryUsed: int
    PeakJobMemoryUsed: int
    _fields_ = [
        ("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION),
        ("IoInfo", IO_COUNTERS),
        ("ProcessMemoryLimit", ctypes.c_size_t),
        ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t),
        ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]


def make_wparam(low: int, high: int) -> int:
    """Win32 `MAKEWPARAM(low, high)` karşılığı: alt ve üst 16 bit sözcükleri birleştirir."""
    return ((high & 0xFFFF) << 16) | (low & 0xFFFF)


def ltrb_to_xywh(left: int, top: int, right: int, bottom: int) -> tuple[int, int, int, int]:
    """`(left, top, right, bottom)` koordinatlarını `(x, y, genişlik, yükseklik)` dörtlüsüne çevirir."""
    return (left, top, right - left, bottom - top)


def rect_from_xywh(rect: tuple[int, int, int, int]) -> RECT:
    """`(x, y, genişlik, yükseklik)` dörtlüsünden Win32 `RECT` yapısı oluşturur."""
    x, y, w, h = rect
    return RECT(x, y, x + w, y + h)


def normalize_exe_path(path: str) -> str:
    """Çalıştırılabilir yolunu büyük-küçük harf duyarsız karşılaştırma için normalleştirir."""
    return PureWindowsPath(path).as_posix().casefold() if path else ""


def build_job_memory_limit_info(limit_bytes: int | None) -> JOBOBJECT_EXTENDED_LIMIT_INFORMATION:
    """İş nesnesi süreç bellek sınırı yapısını kurar; `None` tüm sınırları kaldırır."""
    info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
    if limit_bytes is not None:
        info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_PROCESS_MEMORY
        info.ProcessMemoryLimit = max(0, int(limit_bytes))
    else:
        info.BasicLimitInformation.LimitFlags = 0
        info.ProcessMemoryLimit = 0
    return info


def _user() -> Any:
    user = win32._user()
    user.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
    user.MonitorFromWindow.restype = wintypes.HANDLE
    user.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(MONITORINFO)]
    user.GetMonitorInfoW.restype = wintypes.BOOL
    with suppress(AttributeError):
        user.GetDpiForWindow.argtypes = [wintypes.HWND]
        user.GetDpiForWindow.restype = wintypes.UINT
    user.OpenClipboard.argtypes = [wintypes.HWND]
    user.OpenClipboard.restype = wintypes.BOOL
    user.CloseClipboard.argtypes = []
    user.CloseClipboard.restype = wintypes.BOOL
    user.EmptyClipboard.argtypes = []
    user.EmptyClipboard.restype = wintypes.BOOL
    user.EnumClipboardFormats.argtypes = [wintypes.UINT]
    user.EnumClipboardFormats.restype = wintypes.UINT
    user.GetClipboardData.argtypes = [wintypes.UINT]
    user.GetClipboardData.restype = wintypes.HANDLE
    user.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    user.SetClipboardData.restype = wintypes.HANDLE
    return user


def _kernel() -> Any:
    kernel = win32._kernel()
    kernel.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    kernel.GlobalAlloc.restype = wintypes.HGLOBAL
    kernel.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel.GlobalLock.restype = ctypes.c_void_p
    kernel.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    kernel.GlobalUnlock.restype = wintypes.BOOL
    kernel.GlobalFree.argtypes = [wintypes.HGLOBAL]
    kernel.GlobalFree.restype = wintypes.HGLOBAL
    kernel.K32GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD]
    kernel.K32GetProcessMemoryInfo.restype = wintypes.BOOL
    kernel.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    kernel.CreateJobObjectW.restype = wintypes.HANDLE
    kernel.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    kernel.AssignProcessToJobObject.restype = wintypes.BOOL
    kernel.SetInformationJobObject.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
    ]
    kernel.SetInformationJobObject.restype = wintypes.BOOL
    kernel.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
    kernel.TerminateProcess.restype = wintypes.BOOL
    return kernel


class WinStressApi:
    """`StressApi` protokolünün gerçek Win32 uygulaması."""

    def show_window(self, hwnd: int, cmd: Literal["min", "max", "restore"]) -> None:
        win32.require_windows("Pencere gösterimi yalnızca Windows'ta kullanılabilir")
        _user().ShowWindowAsync(hwnd, SHOW_COMMANDS[cmd])

    def set_window_rect(self, hwnd: int, x: int, y: int, w: int, h: int) -> bool:
        win32.require_windows("Pencere konumlandırma yalnızca Windows'ta kullanılabilir")
        # Eşzamansız: hedef iş parçacığı yanıt vermiyorsa araç beklemez (win32.SWP_ASYNCWINDOWPOS).
        return bool(_user().SetWindowPos(hwnd, 0, x, y, w, h, SWP_NOZORDER | SWP_NOACTIVATE | 0x4000))

    def window_rect(self, hwnd: int) -> tuple[int, int, int, int] | None:
        win32.require_windows("Pencere dikdörtgeni yalnızca Windows'ta kullanılabilir")
        rect = wintypes.RECT()
        if not _user().GetWindowRect(hwnd, ctypes.byref(rect)):
            return None
        return ltrb_to_xywh(rect.left, rect.top, rect.right, rect.bottom)

    def work_area(self, hwnd: int) -> tuple[int, int, int, int]:
        win32.require_windows("Çalışma alanı sorgusu yalnızca Windows'ta kullanılabilir")
        user = _user()
        hmon = user.MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST)
        if hmon:
            info = MONITORINFO()
            info.cbSize = ctypes.sizeof(MONITORINFO)
            if user.GetMonitorInfoW(hmon, ctypes.byref(info)):
                work = info.rcWork
                return ltrb_to_xywh(work.left, work.top, work.right, work.bottom)
        return win32.virtual_screen()

    def window_dpi(self, hwnd: int) -> int:
        win32.require_windows("Pencere DPI sorgusu yalnızca Windows'ta kullanılabilir")
        fn = getattr(_user(), "GetDpiForWindow", None)
        if fn is None:
            return DEFAULT_DPI
        try:
            dpi = int(fn(hwnd))
        except (AttributeError, OSError):
            return DEFAULT_DPI
        return dpi if dpi > 0 else DEFAULT_DPI

    def post_dpi_changed(self, hwnd: int, dpi: int, rect: tuple[int, int, int, int]) -> bool:
        """`WM_DPICHANGED` mesajını `SendMessageTimeoutW` ile gönderir (RECT çağrı süresince yaşar)."""
        win32.require_windows("DPI bildirimi yalnızca Windows'ta kullanılabilir")
        suggested = rect_from_xywh(rect)
        wparam = make_wparam(dpi, dpi)
        result = win32.ULONG_PTR()
        ok = _user().SendMessageTimeoutW(
            hwnd,
            WM_DPICHANGED,
            wparam,
            ctypes.addressof(suggested),
            SMTO_ABORTIFHUNG,
            DPI_MESSAGE_TIMEOUT_MS,
            ctypes.byref(result),
        )
        return bool(ok)

    def broadcast_setting_change(self, area: str, timeout_ms: int) -> None:
        win32.require_windows("Sistem ayar yayını yalnızca Windows'ta kullanılabilir")
        buf = ctypes.create_unicode_buffer(area)
        result = win32.ULONG_PTR()
        _user().SendMessageTimeoutW(
            HWND_BROADCAST,
            WM_SETTINGCHANGE,
            0,
            ctypes.addressof(buf),
            SMTO_ABORTIFHUNG,
            max(0, int(timeout_ms)),
            ctypes.byref(result),
        )

    def _open_clipboard(self) -> bool:
        user = _user()
        for attempt in range(CLIPBOARD_RETRY_COUNT):
            if user.OpenClipboard(None):
                return True
            if attempt + 1 < CLIPBOARD_RETRY_COUNT:
                time.sleep(CLIPBOARD_RETRY_SLEEP_S)
        return False

    def clipboard_formats(self) -> list[int]:
        win32.require_windows("Pano biçim sorgusu yalnızca Windows'ta kullanılabilir")
        if not self._open_clipboard():
            return []
        user = _user()
        formats: list[int] = []
        try:
            fmt = 0
            while True:
                fmt = int(user.EnumClipboardFormats(fmt))
                if fmt == 0:
                    break
                formats.append(fmt)
        finally:
            user.CloseClipboard()
        return formats

    def clipboard_text(self) -> str | None:
        win32.require_windows("Pano okuma yalnızca Windows'ta kullanılabilir")
        if not self._open_clipboard():
            return None
        user = _user()
        kernel = _kernel()
        try:
            handle = user.GetClipboardData(CF_UNICODETEXT)
            if not handle:
                return None
            ptr = kernel.GlobalLock(handle)
            if not ptr:
                return None
            try:
                return ctypes.wstring_at(ptr)
            finally:
                kernel.GlobalUnlock(handle)
        finally:
            user.CloseClipboard()

    def set_clipboard_text(self, text: str) -> bool:
        win32.require_windows("Pano yazma yalnızca Windows'ta kullanılabilir")
        if not self._open_clipboard():
            return False
        user = _user()
        kernel = _kernel()
        hglobal: Any = None
        owned_by_system = False
        try:
            if not user.EmptyClipboard():
                return False
            encoded = text.encode("utf-16-le") + b"\x00\x00"
            hglobal = kernel.GlobalAlloc(GMEM_MOVEABLE, len(encoded))
            if not hglobal:
                return False
            ptr = kernel.GlobalLock(hglobal)
            if not ptr:
                return False
            try:
                ctypes.memmove(ptr, encoded, len(encoded))
            finally:
                kernel.GlobalUnlock(hglobal)
            if not user.SetClipboardData(CF_UNICODETEXT, hglobal):
                return False
            owned_by_system = True
            return True
        finally:
            if hglobal and not owned_by_system:
                kernel.GlobalFree(hglobal)
            user.CloseClipboard()

    def restore_clipboard(self, text: str | None, formats: list[int]) -> bool:
        win32.require_windows("Pano geri yükleme yalnızca Windows'ta kullanılabilir")
        if text is not None:
            return self.set_clipboard_text(text)
        if not formats:
            if not self._open_clipboard():
                return False
            user = _user()
            try:
                return bool(user.EmptyClipboard())
            finally:
                user.CloseClipboard()
        return False

    def send_ctrl_v(self, hwnd: int) -> bool:
        win32.require_windows("Yapıştırma girdisi yalnızca Windows'ta kullanılabilir")
        if not win32.activate(hwnd):
            return False
        win32.send_key_events(keys.combo_events("ctrl+v"))
        return True

    def process_memory_bytes(self, pid: int) -> int | None:
        win32.require_windows("Süreç bellek sorgusu yalnızca Windows'ta kullanılabilir")
        kernel = _kernel()
        handle = kernel.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION | PROCESS_VM_READ, False, pid)
        if not handle:
            return None
        try:
            counters = PROCESS_MEMORY_COUNTERS_EX()
            counters.cb = ctypes.sizeof(PROCESS_MEMORY_COUNTERS_EX)
            if not kernel.K32GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb):
                return None
            return int(counters.PrivateUsage)
        finally:
            kernel.CloseHandle(handle)

    def create_job(self) -> int:
        win32.require_windows("İş nesnesi yalnızca Windows'ta kullanılabilir")
        handle = _kernel().CreateJobObjectW(None, None)
        if not handle:
            raise DriverError("CreateJobObjectW başarısız")
        return int(handle)

    def assign_job(self, job: int, pid: int) -> bool:
        win32.require_windows("İş nesnesi ataması yalnızca Windows'ta kullanılabilir")
        kernel = _kernel()
        proc_handle = kernel.OpenProcess(PROCESS_SET_QUOTA | PROCESS_TERMINATE, False, pid)
        if not proc_handle:
            return False
        try:
            return bool(kernel.AssignProcessToJobObject(job, proc_handle))
        finally:
            kernel.CloseHandle(proc_handle)

    def set_job_memory_limit(self, job: int, limit_bytes: int | None) -> bool:
        win32.require_windows("İş nesnesi bellek sınırı yalnızca Windows'ta kullanılabilir")
        info = build_job_memory_limit_info(limit_bytes)
        return bool(
            _kernel().SetInformationJobObject(
                job,
                JOB_OBJECT_EXTENDED_LIMIT_INFORMATION_CLASS,
                ctypes.byref(info),
                ctypes.sizeof(info),
            )
        )

    def close_handle(self, handle: int) -> None:
        win32.require_windows("Tutamaç kapatma yalnızca Windows'ta kullanılabilir")
        if handle:
            _kernel().CloseHandle(handle)

    def spawn(self, argv: Sequence[str], cwd: str | None) -> int:
        win32.require_windows("İkinci örnek başlatma yalnızca Windows'ta kullanılabilir")
        proc = subprocess.Popen(list(argv), cwd=cwd, shell=False)
        return int(proc.pid)

    def kill_pid(self, pid: int) -> None:
        win32.require_windows("Süreç sonlandırma yalnızca Windows'ta kullanılabilir")
        kernel = _kernel()
        handle = kernel.OpenProcess(PROCESS_TERMINATE, False, pid)
        if not handle:
            return
        try:
            kernel.TerminateProcess(handle, 1)
        finally:
            kernel.CloseHandle(handle)

    def pids_of(self, exe: str) -> set[int]:
        target = normalize_exe_path(exe)
        if not target:
            return set()
        return {p.pid for p in process._processes() if p.exe and normalize_exe_path(p.exe) == target}
