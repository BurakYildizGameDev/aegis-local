"""Win32 pencere, girdi, süreç ve ekran API bağdaştırıcısı."""

from __future__ import annotations

import ctypes
import re
import sys
import threading
import time
from collections.abc import Sequence
from ctypes import wintypes
from pathlib import Path
from typing import Any, Protocol

from aegis.core.errors import DriverError, DriverTimeout
from aegis.core.text import clean_text
from aegis.drivers.windows.types import WindowInfo

# `sys.platform` doğrudan karşılaştırılırsa mypy (Linux'ta) sonrasını erişilemez sayar; bu yüzden değişkenle.
IS_WINDOWS: bool = sys.platform == "win32"


def _windll_type() -> Any:
    return getattr(ctypes, "WinDLL")  # noqa: B009 — Linux tip denetiminde ctypes.WinDLL yok


def _winfunctype(*types: Any) -> Any:
    return getattr(ctypes, "WINFUNCTYPE")(*types)  # noqa: B009 — Linux tip denetiminde yok


def require_windows(what: str) -> None:
    """Windows dışında `DriverError` fırlatır; modül her işletim sisteminde içe aktarılabilir kalır."""
    if not IS_WINDOWS:
        raise DriverError(what)


class KeyEventLike(Protocol):
    @property
    def vk(self) -> int: ...

    @property
    def char(self) -> int: ...

    @property
    def up(self) -> bool: ...


ULONG_PTR = ctypes.c_size_t
WIN_DWORD = ctypes.c_uint32
WIN_LONG = ctypes.c_int32
WIN_WORD = ctypes.c_uint16
WIN_HRESULT = ctypes.c_int32


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", WIN_LONG),
        ("dy", WIN_LONG),
        ("mouseData", WIN_DWORD),
        ("dwFlags", WIN_DWORD),
        ("time", WIN_DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", WIN_WORD),
        ("wScan", WIN_WORD),
        ("dwFlags", WIN_DWORD),
        ("time", WIN_DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", WIN_DWORD), ("wParamL", WIN_WORD), ("wParamH", WIN_WORD)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", WIN_DWORD), ("u", _INPUTUNION)]


if ctypes.sizeof(INPUT) != (40 if ctypes.sizeof(ctypes.c_void_p) == 8 else 28):
    raise RuntimeError("INPUT yapısı beklenmeyen boyutta")


def _dll(name: str) -> Any:
    require_windows("Win32 API yalnızca Windows'ta kullanılabilir")
    return _windll_type()(name, use_last_error=True)


def _user() -> Any:
    user = _dll("user32")
    user.GetSystemMetrics.argtypes = [ctypes.c_int]
    user.GetSystemMetrics.restype = ctypes.c_int
    user.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user.GetWindowThreadProcessId.restype = wintypes.DWORD
    user.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    user.GetWindowTextLengthW.restype = ctypes.c_int
    user.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user.GetWindowTextW.restype = ctypes.c_int
    user.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user.GetClassNameW.restype = ctypes.c_int
    user.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user.GetWindowRect.restype = wintypes.BOOL
    user.IsWindow.argtypes = [wintypes.HWND]
    user.IsWindow.restype = wintypes.BOOL
    user.IsWindowVisible.argtypes = [wintypes.HWND]
    user.IsWindowVisible.restype = wintypes.BOOL
    user.IsIconic.argtypes = [wintypes.HWND]
    user.IsIconic.restype = wintypes.BOOL
    user.GetForegroundWindow.restype = wintypes.HWND
    user.SetForegroundWindow.argtypes = [wintypes.HWND]
    user.SetForegroundWindow.restype = wintypes.BOOL
    user.BringWindowToTop.argtypes = [wintypes.HWND]
    user.BringWindowToTop.restype = wintypes.BOOL
    user.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
    user.AttachThreadInput.restype = wintypes.BOOL
    user.SwitchToThisWindow.argtypes = [wintypes.HWND, wintypes.BOOL]
    user.SwitchToThisWindow.restype = None
    user.SetWindowPos.argtypes = [
        wintypes.HWND,
        wintypes.HWND,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.UINT,
    ]
    user.SetWindowPos.restype = wintypes.BOOL
    user.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
    user.GetWindow.restype = wintypes.HWND
    user.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
    user.GetWindowLongW.restype = wintypes.LONG
    user.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
    user.GetAncestor.restype = wintypes.HWND
    user.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    user.ShowWindowAsync.argtypes = [wintypes.HWND, ctypes.c_int]
    user.ShowWindowAsync.restype = wintypes.BOOL
    user.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user.IsHungAppWindow.argtypes = [wintypes.HWND]
    user.IsHungAppWindow.restype = wintypes.BOOL
    user.SendMessageTimeoutW.argtypes = [
        wintypes.HWND,
        wintypes.UINT,
        wintypes.WPARAM,
        wintypes.LPARAM,
        wintypes.UINT,
        wintypes.UINT,
        ctypes.POINTER(ULONG_PTR),
    ]
    user.SendMessageTimeoutW.restype = ULONG_PTR
    user.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
    user.SendInput.restype = wintypes.UINT
    user.GetDC.argtypes = [wintypes.HWND]
    user.GetDC.restype = wintypes.HDC
    user.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
    user.EnumWindows.restype = wintypes.BOOL
    user.EnumChildWindows.restype = wintypes.BOOL
    user.OpenInputDesktop.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    user.OpenInputDesktop.restype = wintypes.HANDLE
    user.CloseDesktop.argtypes = [wintypes.HANDLE]
    user.CloseDesktop.restype = wintypes.BOOL
    user.GetUserObjectInformationW.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        wintypes.LPVOID,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
    ]
    user.GetUserObjectInformationW.restype = wintypes.BOOL
    user.GetGuiResources.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    user.GetGuiResources.restype = wintypes.DWORD
    return user


def _last_error() -> int:
    getter = getattr(ctypes, "get_last_error", None)
    return int(getter()) if getter is not None else 0


def _kernel() -> Any:
    kernel = _dll("kernel32")
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    kernel.GetExitCodeProcess.restype = wintypes.BOOL
    kernel.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.LPWSTR,
        ctypes.POINTER(wintypes.DWORD),
    ]
    kernel.QueryFullProcessImageNameW.restype = wintypes.BOOL
    kernel.GetCurrentProcessId.restype = wintypes.DWORD
    kernel.GetCurrentThreadId.argtypes = []
    kernel.GetCurrentThreadId.restype = wintypes.DWORD
    kernel.GetPackageFamilyName.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.UINT), wintypes.LPWSTR]
    kernel.GetPackageFamilyName.restype = wintypes.LONG
    kernel.LoadLibraryExW.argtypes = [wintypes.LPCWSTR, wintypes.HANDLE, wintypes.DWORD]
    kernel.LoadLibraryExW.restype = wintypes.HMODULE
    kernel.FreeLibrary.argtypes = [wintypes.HMODULE]
    kernel.FreeLibrary.restype = wintypes.BOOL
    kernel.FindResourceW.argtypes = [wintypes.HMODULE, wintypes.LPCWSTR, wintypes.LPCWSTR]
    kernel.FindResourceW.restype = wintypes.HRSRC
    kernel.SizeofResource.argtypes = [wintypes.HMODULE, wintypes.HRSRC]
    kernel.SizeofResource.restype = wintypes.DWORD
    kernel.LoadResource.argtypes = [wintypes.HMODULE, wintypes.HRSRC]
    kernel.LoadResource.restype = wintypes.HGLOBAL
    kernel.LockResource.argtypes = [wintypes.HGLOBAL]
    kernel.LockResource.restype = wintypes.LPVOID
    return kernel


def set_dpi_awareness() -> bool:
    require_windows("DPI farkındalığı yalnızca Windows'ta")
    user = _user()
    try:
        if user.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
            return True
    except AttributeError:
        pass
    try:
        return bool(_windll_type()("shcore", use_last_error=True).SetProcessDpiAwareness(2) == 0)
    except (AttributeError, OSError):
        return False


def virtual_screen() -> tuple[int, int, int, int]:
    user = _user()
    return tuple(int(user.GetSystemMetrics(i)) for i in (76, 77, 78, 79))  # type: ignore[return-value]


def _pid(hwnd: int) -> int:
    pid = wintypes.DWORD()
    _user().GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return int(pid.value)


def _text(hwnd: int) -> str:
    user = _user()
    length = int(user.GetWindowTextLengthW(hwnd))
    buf = ctypes.create_unicode_buffer(min(length + 1, 32768))
    user.GetWindowTextW(hwnd, buf, len(buf))
    return clean_text(buf.value)


def _class(hwnd: int) -> str:
    buf = ctypes.create_unicode_buffer(256)
    _user().GetClassNameW(hwnd, buf, len(buf))
    return buf.value


def window_rect(hwnd: int) -> tuple[int, int, int, int]:
    require_windows("Pencere dikdörtgeni yalnızca Windows'ta")
    rect = wintypes.RECT()
    try:
        dwm = _windll_type()("dwmapi", use_last_error=True)
        dwm.DwmGetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD]
        dwm.DwmGetWindowAttribute.restype = WIN_HRESULT
        if dwm.DwmGetWindowAttribute(hwnd, 9, ctypes.byref(rect), ctypes.sizeof(rect)) == 0:
            return rect.left, rect.top, rect.right, rect.bottom
    except (AttributeError, OSError):
        pass
    if not _user().GetWindowRect(hwnd, ctypes.byref(rect)):
        raise DriverError("GetWindowRect başarısız")
    return rect.left, rect.top, rect.right, rect.bottom


def client_rect_screen(hwnd: int) -> tuple[int, int, int, int] | None:
    """(W9) Pencerenin istemci alanı (başlık çubuğu ve kenarlık hariç), ekran koordinatlarında; olmazsa
    None."""
    require_windows("İstemci alanı yalnızca Windows'ta")
    rect = wintypes.RECT()
    origin = wintypes.POINT(0, 0)
    user = _user()
    if not user.GetClientRect(hwnd, ctypes.byref(rect)) or not user.ClientToScreen(
        hwnd, ctypes.byref(origin)
    ):
        return None
    if rect.right <= 0 or rect.bottom <= 0:
        return None
    return origin.x, origin.y, origin.x + rect.right, origin.y + rect.bottom


def window_thread_id(hwnd: int) -> int:
    """(W9b) Pencerenin sahibi olan (UI) iş parçacığı; geçersiz pencere ya da Windows dışı → 0."""
    if not IS_WINDOWS or not hwnd:
        return 0
    try:
        return int(_user().GetWindowThreadProcessId(hwnd, None))
    except OSError:
        return 0


def window_info(hwnd: int) -> WindowInfo | None:
    require_windows("Pencere sorgusu yalnızca Windows'ta")
    user = _user()
    if not user.IsWindow(hwnd):
        return None
    pid = _pid(hwnd)
    process = ""
    try:
        kernel = _kernel()
        handle = kernel.OpenProcess(0x1000, False, pid)
        if handle:
            try:
                buf = ctypes.create_unicode_buffer(32768)
                size = wintypes.DWORD(len(buf))
                if kernel.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
                    process = buf.value.rsplit("\\", 1)[-1]
            finally:
                kernel.CloseHandle(handle)
    except (AttributeError, OSError):
        pass
    children: list[tuple[str, int]] = []
    if _class(hwnd) == "ApplicationFrameWindow":
        callback_type = _winfunctype(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        user.EnumChildWindows.argtypes = [wintypes.HWND, callback_type, wintypes.LPARAM]

        def visit(child: int, _: int) -> bool:
            children.append((_class(child), _pid(child)))
            return True

        user.EnumChildWindows(hwnd, callback_type(visit), 0)
    try:
        rect = window_rect(hwnd)
    except DriverError:
        if not user.IsWindow(hwnd):
            return None  # pencere sorgu sırasında kapandı (ör. iletişim kutusu kapanırken ön plandaydı)
        raise
    cloaked = wintypes.DWORD()
    try:
        dwm = _windll_type()("dwmapi", use_last_error=True)
        dwm.DwmGetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD]
        dwm.DwmGetWindowAttribute.restype = WIN_HRESULT
        dwm.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(cloaked), ctypes.sizeof(cloaked))
    except (AttributeError, OSError):
        pass
    return WindowInfo(
        hwnd,
        pid,
        process,
        _class(hwnd),
        _text(hwnd),
        rect,
        bool(user.IsWindowVisible(hwnd)) and cloaked.value == 0,
        bool(user.IsIconic(hwnd)),
        int(user.GetWindow(hwnd, 4) or 0),
        tuple(children),
    )


def enum_top_windows() -> list[WindowInfo]:
    require_windows("Pencere sorgusu yalnızca Windows'ta")
    result: list[WindowInfo] = []
    callback_type = _winfunctype(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    _user().EnumWindows.argtypes = [callback_type, wintypes.LPARAM]

    def visit(hwnd: int, _: int) -> bool:
        info = window_info(hwnd)
        if info and info.visible:
            result.append(info)
        return True

    _user().EnumWindows(callback_type(visit), 0)
    return result


def foreground_window() -> int:
    return int(_user().GetForegroundWindow() or 0)


def root_owner(hwnd: int) -> int:
    return int(_user().GetAncestor(hwnd, 3) or hwnd)


class _MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", wintypes.RECT),
        ("rcWork", wintypes.RECT),
        ("dwFlags", wintypes.DWORD),
    ]


def on_monitor(x: int, y: int) -> bool:
    """(W10) Nokta bir monitörde mi (`MONITOR_DEFAULTTONULL`)? Monitörler arası boşluk da dışarıdadır."""
    require_windows("Monitör sorgusu yalnızca Windows'ta")
    user = _user()
    user.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
    user.MonitorFromPoint.restype = wintypes.HANDLE
    return bool(user.MonitorFromPoint(wintypes.POINT(x, y), 0))


def fitted_rect(
    rect: tuple[int, int, int, int], work: tuple[int, int, int, int]
) -> tuple[int, int, int, int]:
    """Dikdörtgeni (x1, y1, x2, y2) çalışma alanına taşır; sığmıyorsa küçültür."""
    w, h = min(rect[2] - rect[0], work[2] - work[0]), min(rect[3] - rect[1], work[3] - work[1])
    x = min(max(rect[0], work[0]), work[2] - w)
    y = min(max(rect[1], work[1]), work[3] - h)
    return x, y, x + w, y + h


def fit_to_work_area(hwnd: int) -> bool:
    """(W10) Ekrandan ya da görev çubuğunun altına taşan pencereyi bulunduğu monitörün çalışma alanına alır.
    Yalnız hedef uygulamanın penceresi için çağrılır; küçültülmüş, büyütülmüş ve donmuş pencereye dokunmaz."""
    require_windows("Pencere konumlandırma yalnızca Windows'ta")
    user = _user()
    if user.IsIconic(hwnd) or user.IsZoomed(hwnd) or user.IsHungAppWindow(hwnd):
        return False
    user.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
    user.MonitorFromWindow.restype = wintypes.HANDLE
    # stress_win32 aynı DLL nesnesine kendi yapısını bağlar; imza her çağrıda yeniden yazılır.
    user.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
    info = _MONITORINFO(cbSize=ctypes.sizeof(_MONITORINFO))
    rect = wintypes.RECT()
    monitor = wintypes.HANDLE(user.MonitorFromWindow(hwnd, 2))  # MONITOR_DEFAULTTONEAREST
    if not user.GetMonitorInfoW(monitor, ctypes.byref(info)):
        return False
    if not user.GetWindowRect(hwnd, ctypes.byref(rect)):
        return False
    old = (rect.left, rect.top, rect.right, rect.bottom)
    work = info.rcWork
    new = fitted_rect(old, (work.left, work.top, work.right, work.bottom))
    if new == old:
        return False
    flags = 0x0004 | 0x0010 | SWP_ASYNCWINDOWPOS  # NOZORDER | NOACTIVATE
    return bool(user.SetWindowPos(hwnd, None, new[0], new[1], new[2] - new[0], new[3] - new[1], flags))


def window_at(x: int, y: int) -> int:
    """(W9) Ekran noktasındaki en üstteki pencere (`WindowFromPoint`); ekran dışında 0.

    (W10) `WindowFromPoint` ekranın dışına taşan pencereyi de bulur, ama `SendInput` imleci ekran kenarına
    sıkıştırır: tıklama hedefe değil kenardaki pencereye (görev çubuğu) düşer. Önce monitöre bakılır."""
    require_windows("Pencere sorgusu yalnızca Windows'ta")
    if not on_monitor(x, y):
        return 0
    user = _user()
    user.WindowFromPoint.argtypes = [wintypes.POINT]
    user.WindowFromPoint.restype = wintypes.HWND
    return int(user.WindowFromPoint(wintypes.POINT(x, y)) or 0)


def class_at(x: int, y: int) -> str:
    """(ADR 0069) Noktadaki en üst pencerenin sınıfı; pencere yoksa boş."""
    hwnd = window_at(x, y)
    return _class(hwnd) if hwnd else ""


def top_level(hwnd: int) -> int:
    """(W9) Ebeveyn zincirinin kökü (`GA_ROOT`): başka süreçteki çocuk pencere (WebView2, UWP CoreWindow)
    barındıran üst düzey pencereye çıkılır."""
    return int(_user().GetAncestor(hwnd, 2) or hwnd)


def window_pid(hwnd: int) -> int:
    return _pid(hwnd)


# (W9) Başka iş parçacığının penceresine eşzamanlı ShowWindow/SetWindowPos/BringWindowToTop, o iş parçacığı
# yanıt vermiyorsa sonsuza dek bekleyebilir (üçüncü turda bir koşu 20 dk asılı kaldı): hep eşzamansız sürüm.
SWP_ASYNCWINDOWPOS = 0x4000


def minimize(hwnd: int) -> None:
    _user().ShowWindowAsync(hwnd, 6)


def restore(hwnd: int) -> None:
    _user().ShowWindowAsync(hwnd, 9)


def _bring_to_top(hwnd: int) -> None:
    flags = 0x0001 | 0x0002 | SWP_ASYNCWINDOWPOS  # SWP_NOSIZE | SWP_NOMOVE
    _user().SetWindowPos(hwnd, ctypes.c_void_p(0), 0, 0, 0, 0, flags)


def raise_window(hwnd: int) -> None:
    """(W9b, ADR 0048) Pencereyi ve sahibini Z-sırasında üste alır; odağı ve yerini değiştirmez.

    Windows bir pencereyi ön plan sayarken başka uygulamanın penceresini üstte bırakabilir. Ön plan hakkı
    olmayan süreçte `HWND_TOP` etkisiz kalır; TOPMOST → NOTOPMOST sıçraması çalışır. Zaten TOPMOST olan
    pencereye dokunulmaz (özelliği silinirdi), donmuş pencereye de."""
    user = _user()
    flags = 0x0001 | 0x0002 | 0x0010 | SWP_ASYNCWINDOWPOS  # NOSIZE | NOMOVE | NOACTIVATE
    for window in dict.fromkeys((root_owner(hwnd), hwnd)):
        if not window or user.IsHungAppWindow(window) or user.GetWindowLongW(window, -20) & 0x0008:
            continue
        user.SetWindowPos(window, ctypes.c_void_p(-1), 0, 0, 0, 0, flags)
        user.SetWindowPos(window, ctypes.c_void_p(-2), 0, 0, 0, 0, flags)


def post_close(hwnd: int) -> None:
    _user().PostMessageW(hwnd, 0x10, 0, 0)


def is_hung(hwnd: int) -> bool:
    return bool(_user().IsHungAppWindow(hwnd))


def is_iconic(hwnd: int) -> bool:
    return bool(_user().IsIconic(hwnd))


WM_NULL = 0x0000
SMTO_ABORTIFHUNG = 0x0002


def send_message_timeout_null(hwnd: int, timeout_ms: int = 5000) -> bool:
    """Hedef pencereye `WM_NULL` gönderir; yanıt verirse True, donmuş/zaman aşımıysa False."""
    require_windows("Pencere yanıt sorgusu yalnızca Windows'ta")
    result = ULONG_PTR()
    ok = _user().SendMessageTimeoutW(hwnd, WM_NULL, 0, 0, SMTO_ABORTIFHUNG, timeout_ms, ctypes.byref(result))
    return bool(ok)


EM_GETLIMITTEXT = 0x00D5


def edit_text_limit(x: int, y: int, hwnd: int = 0) -> int | None:
    """(W9) Win32 Edit/RichEdit (WinForms `...EDIT...` dahil) denetiminin karakter sınırı (`EM_GETLIMITTEXT`).

    UIA ValuePattern metni `WM_SETTEXT` ile yazar ve `EM_LIMITTEXT` sınırını aşar; kullanıcı klavyeyle ya da
    yapıştırarak sınırdan uzun metin giremez. `hwnd` verilirse (UIA öğesinin NativeWindowHandle'ı) o
    pencereye, yoksa noktadaki pencereye bakılır. Edit değilse ya da sorgu yanıtsızsa None."""
    require_windows("Pencere sorgusu yalnızca Windows'ta")
    hwnd = hwnd or window_at(x, y)
    if not hwnd:
        return None
    cls = _class(hwnd).casefold()
    if not (cls == "edit" or cls.startswith("richedit") or ".edit." in cls):
        return None
    result = ULONG_PTR()
    ok = _user().SendMessageTimeoutW(
        hwnd, EM_GETLIMITTEXT, 0, 0, SMTO_ABORTIFHUNG, 1000, ctypes.byref(result)
    )
    return int(result.value) if ok and result.value else None


ACTIVATE_TIMEOUT_S = 5.0
_activation_lock = threading.Lock()
_stuck_activation: threading.Thread | None = None


def activate(hwnd: int, timeout_s: float = ACTIVATE_TIMEOUT_S) -> bool:
    """Pencereyi ön plana alır ve kök sahipliğini sınırlı süre doğrular.

    (W9) Öne alma, girdi kuyruğu bağlanan (`AttachThreadInput`) ve ileti bekleyen çağrılar içerir; hedef
    iş parçacığı o an meşgulse çağrı dönmeyebilir (gerçek turda iki kez arka plan → ön plan stresinde koşu
    20 dk asılı kaldı). Bu yüzden ayrı bir iş parçacığında, `timeout_s` sınırıyla çalışır; aşılırsa
    `DriverTimeout` yükselir (kurtarma merdiveni ele alır). Takılan iş parçacığı bitene dek (çoğunlukla
    uygulama yeniden başlatılınca) yeni öne alma denemesi yapılmaz, aynı hata yükselir."""
    require_windows("Pencere etkinleştirme yalnızca Windows'ta")
    global _stuck_activation
    with _activation_lock:
        if _stuck_activation is not None:
            if _stuck_activation.is_alive():
                raise DriverTimeout("Önceki pencere öne alma çağrısı hâlâ dönmedi")
            _stuck_activation = None
    result: list[bool] = []
    error: list[BaseException] = []

    def work() -> None:
        try:
            result.append(_activate_now(hwnd))
        except BaseException as exc:  # çağıran iş parçacığında yeniden yükseltilir
            error.append(exc)

    worker = threading.Thread(target=work, name="aegis-activate", daemon=True)
    worker.start()
    worker.join(timeout_s)
    if worker.is_alive():
        with _activation_lock:
            _stuck_activation = worker
        raise DriverTimeout(f"Pencere öne alma {timeout_s:.0f} sn içinde dönmedi (hedef yanıt vermiyor)")
    if error:
        raise error[0]
    return result[0]


def _activate_now(hwnd: int) -> bool:
    user = _user()
    target = root_owner(hwnd)
    if user.IsHungAppWindow(hwnd):
        # Donmuş pencereye girdi kuyruğu bağlamak ve Z-sırası değiştirmek aracı da kilitleyebilir.
        return root_owner(foreground_window()) == target
    if user.IsIconic(hwnd):
        restore(hwnd)
    elif root_owner(foreground_window()) == target:
        # Zaten önde: girdi gönderilmez (tek Alt, menü çubuğu olan uygulamada menü moduna geçirir).
        return True
    for attempt in range(3):
        if attempt == 1:
            # İlk deneme kilide takıldıysa bir kez Alt bas/bırak: ön plan kilidini açar.
            _send(
                [
                    INPUT(type=1, ki=KEYBDINPUT(0x12, 0, 0, 0, 0)),
                    INPUT(type=1, ki=KEYBDINPUT(0x12, 0, 0x0002, 0, 0)),
                ]
            )
        user.SetForegroundWindow(hwnd)
        if root_owner(foreground_window()) == target:
            return True
        if attempt < 2:
            time.sleep(0.05)
    # Yedek 1: ön plan / hedef iş parçacığına bağlanarak öne getir, her durumda ayrıl.
    fg = foreground_window()
    fg_tid = int(user.GetWindowThreadProcessId(fg, ctypes.byref(wintypes.DWORD()))) if fg else 0
    target_tid = int(user.GetWindowThreadProcessId(hwnd, ctypes.byref(wintypes.DWORD())))
    cur_tid = int(_kernel().GetCurrentThreadId())
    attached_fg = (
        bool(user.AttachThreadInput(cur_tid, fg_tid, True)) if fg_tid and fg_tid != cur_tid else False
    )
    attached_target = (
        bool(user.AttachThreadInput(cur_tid, target_tid, True))
        if target_tid and target_tid not in (cur_tid, fg_tid)
        else False
    )
    try:
        _bring_to_top(hwnd)
        user.SetForegroundWindow(hwnd)
    finally:
        if attached_target:
            user.AttachThreadInput(cur_tid, target_tid, False)
        if attached_fg:
            user.AttachThreadInput(cur_tid, fg_tid, False)
    if root_owner(foreground_window()) == target:
        return True
    # Yedek 2: yalnızca hedef pencere için TOPMOST/NOTOPMOST Z-sırası sıçraması + SwitchToThisWindow.
    swp_flags = 0x0001 | 0x0002 | 0x0040 | SWP_ASYNCWINDOWPOS  # NOSIZE | NOMOVE | SHOWWINDOW
    user.SetWindowPos(hwnd, ctypes.c_void_p(-1), 0, 0, 0, 0, swp_flags)
    user.SetWindowPos(hwnd, ctypes.c_void_p(-2), 0, 0, 0, 0, swp_flags)
    user.SwitchToThisWindow(hwnd, True)
    user.SetForegroundWindow(hwnd)
    if root_owner(foreground_window()) == target:
        return True
    # Yedek 3 (son çare): yalnızca hedef pencereyi küçültüp geri yükle.
    minimize(hwnd)
    time.sleep(0.05)
    restore(hwnd)
    _bring_to_top(hwnd)
    user.SwitchToThisWindow(hwnd, True)
    user.SetForegroundWindow(hwnd)
    return root_owner(foreground_window()) == target


def _mouse(flags: int, x: int = 0, y: int = 0, data: int = 0) -> INPUT:
    return INPUT(type=0, mi=MOUSEINPUT(x, y, data, flags, 0, 0))


def _send(inputs: Sequence[INPUT]) -> None:
    arr = (INPUT * len(inputs))(*inputs)
    sent = _user().SendInput(len(arr), arr, ctypes.sizeof(INPUT))
    if sent != len(arr):
        raise DriverError("SendInput eksik olay ekledi (UIPI engeli olabilir)")


def _absolute(x: int, y: int) -> tuple[int, int]:
    vx, vy, vw, vh = virtual_screen()
    return ((x - vx) * 65535 // max(1, vw - 1), (y - vy) * 65535 // max(1, vh - 1))


def mouse_click(x: int, y: int, button: str = "left") -> None:
    if button not in {"left", "right"}:
        raise ValueError("button left veya right olmalı")
    ax, ay = _absolute(x, y)
    move = 0x8000 | 0x4000 | 0x0001
    down, up = (0x0002, 0x0004) if button == "left" else (0x0008, 0x0010)
    _send([_mouse(move, ax, ay), _mouse(down), _mouse(up)])


def mouse_drag(x1: int, y1: int, x2: int, y2: int, duration_s: float, steps: int = 12) -> None:
    steps = max(1, steps)
    ax, ay = _absolute(x1, y1)
    _send([_mouse(0x8000 | 0x4000 | 1, ax, ay), _mouse(2)])
    for i in range(1, steps + 1):
        x, y = _absolute(x1 + (x2 - x1) * i // steps, y1 + (y2 - y1) * i // steps)
        _send([_mouse(0x8000 | 0x4000 | 1, x, y)])
        if duration_s > 0:
            time.sleep(min(duration_s / steps, 1.0))
    _send([_mouse(4)])


def mouse_wheel(x: int, y: int, clicks: int, horizontal: bool = False) -> None:
    ax, ay = _absolute(x, y)
    _send(
        [
            _mouse(0x8000 | 0x4000 | 1, ax, ay),
            _mouse(0x1000 if horizontal else 0x0800, data=clicks * 120),
        ]
    )


def send_key_events(events: Sequence[KeyEventLike]) -> None:
    extended = {0x21, 0x22, 0x23, 0x24, 0x2D, 0x2E, 0x25, 0x26, 0x27, 0x28, 0xA3, 0xA5}
    inputs = []
    for event in events:
        flags = 0x0002 if event.up else 0
        if event.char:
            flags |= 0x0004
            inputs.append(INPUT(type=1, ki=KEYBDINPUT(0, event.char, flags, 0, 0)))
        else:
            if event.vk in extended:
                flags |= 0x0001
            # (ADR 0068) Gerçek klavye tarama kodu da gönderir; Flutter kodu 0 olan Ctrl+A'yı tanımıyordu.
            scan = _user().MapVirtualKeyW(event.vk, 0) & 0xFF
            inputs.append(INPUT(type=1, ki=KEYBDINPUT(event.vk, scan, flags, 0, 0)))
    if inputs:
        _send(inputs)


def capture_rect(x1: int, y1: int, x2: int, y2: int) -> tuple[int, int, bytes]:
    require_windows("Ekran yakalama yalnızca Windows'ta")
    width, height = x2 - x1, y2 - y1
    if width <= 0 or height <= 0:
        raise DriverError("Boş yakalama dikdörtgeni")
    gdi, user = _dll("gdi32"), _user()
    gdi.CreateCompatibleDC.argtypes = [wintypes.HDC]
    gdi.CreateCompatibleDC.restype = wintypes.HDC
    gdi.CreateCompatibleBitmap.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
    gdi.CreateCompatibleBitmap.restype = wintypes.HBITMAP
    gdi.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
    gdi.SelectObject.restype = wintypes.HGDIOBJ
    gdi.BitBlt.argtypes = [
        wintypes.HDC,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.HDC,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.DWORD,
    ]
    gdi.BitBlt.restype = wintypes.BOOL
    gdi.DeleteObject.argtypes = [wintypes.HGDIOBJ]
    gdi.DeleteDC.argtypes = [wintypes.HDC]
    gdi.GetDIBits.argtypes = [
        wintypes.HDC,
        wintypes.HBITMAP,
        wintypes.UINT,
        wintypes.UINT,
        wintypes.LPVOID,
        wintypes.LPVOID,
        wintypes.UINT,
    ]
    gdi.GetDIBits.restype = ctypes.c_int
    screen = user.GetDC(0)
    memory = gdi.CreateCompatibleDC(screen)
    bitmap = gdi.CreateCompatibleBitmap(screen, width, height)
    old = gdi.SelectObject(memory, bitmap)
    try:
        if not gdi.BitBlt(memory, 0, 0, width, height, screen, x1, y1, 0x00CC0020 | 0x40000000):
            raise DriverError("BitBlt başarısız")

        class BIH(ctypes.Structure):
            _fields_ = [
                ("biSize", wintypes.DWORD),
                ("biWidth", wintypes.LONG),
                ("biHeight", wintypes.LONG),
                ("biPlanes", wintypes.WORD),
                ("biBitCount", wintypes.WORD),
                ("biCompression", wintypes.DWORD),
                ("biSizeImage", wintypes.DWORD),
                ("biXPelsPerMeter", wintypes.LONG),
                ("biYPelsPerMeter", wintypes.LONG),
                ("biClrUsed", wintypes.DWORD),
                ("biClrImportant", wintypes.DWORD),
            ]

        class BI(ctypes.Structure):
            _fields_ = [("bmiHeader", BIH), ("bmiColors", wintypes.DWORD * 3)]

        info = BI()
        info.bmiHeader = BIH(ctypes.sizeof(BIH), width, -height, 1, 32, 0, width * height * 4, 0, 0, 0, 0)
        pixels = ctypes.create_string_buffer(width * height * 4)
        if not gdi.GetDIBits(memory, bitmap, 0, height, pixels, ctypes.byref(info), 0):
            raise DriverError("GetDIBits başarısız")
        return width, height, pixels.raw
    finally:
        gdi.SelectObject(memory, old)
        gdi.DeleteObject(bitmap)
        gdi.DeleteDC(memory)
        user.ReleaseDC(0, screen)


def _advapi() -> Any:
    advapi = _dll("advapi32")
    advapi.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    advapi.OpenProcessToken.restype = wintypes.BOOL
    advapi.GetTokenInformation.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        wintypes.LPVOID,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
    ]
    advapi.GetTokenInformation.restype = wintypes.BOOL
    return advapi


def process_elevated(pid: int) -> bool:
    require_windows("Süreç belirteci yalnızca Windows'ta")
    kernel = _kernel()
    handle: Any = None
    token = wintypes.HANDLE()
    try:
        handle = kernel.OpenProcess(0x1000, False, pid)
        if not handle:
            return True
        advapi = _advapi()
        if not advapi.OpenProcessToken(handle, 0x0008, ctypes.byref(token)):
            return True
        value, size = wintypes.DWORD(), wintypes.DWORD()
        ok = advapi.GetTokenInformation(
            token, 20, ctypes.byref(value), ctypes.sizeof(value), ctypes.byref(size)
        )
        return bool(value.value) if ok else True
    except OSError:
        return True
    finally:
        if token.value:
            kernel.CloseHandle(token)
        if handle:
            kernel.CloseHandle(handle)


def self_elevated() -> bool:
    require_windows("Belirteç sorgusu yalnızca Windows'ta")
    return process_elevated(_kernel().GetCurrentProcessId())


def package_family_name(pid: int) -> str | None:
    require_windows("Paket sorgusu yalnızca Windows'ta")
    kernel = _kernel()
    handle = kernel.OpenProcess(0x1000, False, pid)
    if not handle:
        return None
    try:
        size = wintypes.UINT(0)
        result = kernel.GetPackageFamilyName(handle, ctypes.byref(size), None)
        if result == 15700:
            return None
        if result not in (122, 0):
            return None
        buf = ctypes.create_unicode_buffer(size.value)
        return buf.value if kernel.GetPackageFamilyName(handle, ctypes.byref(size), buf) == 0 else None
    finally:
        kernel.CloseHandle(handle)


def process_image_name(pid: int) -> str:
    require_windows("Süreç sorgusu yalnızca Windows'ta")
    kernel = _kernel()
    handle = kernel.OpenProcess(0x1000, False, pid)
    if not handle:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(32768)
        size = wintypes.DWORD(len(buf))
        return (
            buf.value.rsplit("\\", 1)[-1]
            if kernel.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size))
            else ""
        )
    finally:
        kernel.CloseHandle(handle)


PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
SYNCHRONIZE = 0x00100000
WAIT_OBJECT_0 = 0


def open_process(pid: int) -> int | None:
    """Sürecin bittikten sonra da çıkış kodunu okutan tutamacı; açılamazsa None. `close_process` kapatır."""
    require_windows("Süreç sorgusu yalnızca Windows'ta")
    handle = _kernel().OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE, False, pid)
    return int(handle) if handle else None


def process_exit_code(handle: int) -> int | None:
    """Biten sürecin çıkış kodu (işaretsiz, `Popen.poll` gibi); süreç yaşıyorsa None."""
    kernel = _kernel()
    if kernel.WaitForSingleObject(handle, 0) != WAIT_OBJECT_0:
        return None
    code = wintypes.DWORD()
    return int(code.value) if kernel.GetExitCodeProcess(handle, ctypes.byref(code)) else None


def close_process(handle: int) -> None:
    _kernel().CloseHandle(handle)


GR_GDIOBJECTS = 0
GR_USEROBJECTS = 1


def gui_resources(pid: int) -> tuple[int, int] | None:
    """Sürecin (GDI, USER) nesne sayılarını döndürür; süreç açılamazsa None."""
    require_windows("GUI kaynak sorgusu yalnızca Windows'ta")
    kernel = _kernel()
    handle = kernel.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return None
    try:
        user = _user()
        gdi = int(user.GetGuiResources(handle, GR_GDIOBJECTS))
        usr = int(user.GetGuiResources(handle, GR_USEROBJECTS))
        return gdi, usr
    finally:
        kernel.CloseHandle(handle)


def is_screen_locked() -> bool | None:
    """Etkileşimli masaüstü adını okuyarak ekranın kilitli olup olmadığını bildirir."""
    if not IS_WINDOWS:
        return None
    user = _user()
    hdesk = user.OpenInputDesktop(0, False, 0x0001)
    if not hdesk:
        return True if _last_error() == 5 else None
    try:
        buf = ctypes.create_unicode_buffer(256)
        needed = wintypes.DWORD()
        ok = user.GetUserObjectInformationW(hdesk, 2, buf, ctypes.sizeof(buf), ctypes.byref(needed))
        if ok and buf.value:
            return buf.value.casefold() != "default"
        return None
    finally:
        user.CloseDesktop(hdesk)


LOAD_LIBRARY_AS_DATAFILE = 0x00000002
RT_MANIFEST = 24
_XML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
_REQ_EXEC_RE = re.compile(r"<requestedExecutionLevel\b[^>]*>", re.IGNORECASE)
_ADMIN_LEVEL_RE = re.compile(
    r"""\blevel\s*=\s*(?:"requireAdministrator"|'requireAdministrator')""",
    re.IGNORECASE,
)


def manifest_requires_admin(manifest_xml: bytes | str) -> bool:
    """Gömülü Windows manifest XML'inde `requireAdministrator` olup olmadığını döndürür."""
    if isinstance(manifest_xml, bytes):
        if manifest_xml.startswith((b"\xff\xfe", b"\xfe\xff")):
            text = manifest_xml.decode("utf-16", errors="replace")
        else:
            text = manifest_xml.decode("utf-8-sig", errors="replace")
    else:
        text = manifest_xml
    uncommented = _XML_COMMENT_RE.sub("", text)
    return any(_ADMIN_LEVEL_RE.search(match.group(0)) for match in _REQ_EXEC_RE.finditer(uncommented))


def read_exe_manifest(exe_path: Path) -> bytes | None:
    """Hedef `.exe` içindeki `RT_MANIFEST` kaynağını salt okunur veri dosyası olarak okur."""
    if not IS_WINDOWS:
        return None
    kernel = _kernel()
    hmod = kernel.LoadLibraryExW(str(exe_path), None, LOAD_LIBRARY_AS_DATAFILE)
    if not hmod:
        return None
    try:
        rt_manifest = ctypes.cast(ctypes.c_void_p(RT_MANIFEST), wintypes.LPCWSTR)
        for res_id in (1, 2):
            res_name = ctypes.cast(ctypes.c_void_p(res_id), wintypes.LPCWSTR)
            hrsrc = kernel.FindResourceW(hmod, res_name, rt_manifest)
            if not hrsrc:
                continue
            size = int(kernel.SizeofResource(hmod, hrsrc))
            if size <= 0:
                continue
            hglob = kernel.LoadResource(hmod, hrsrc)
            if not hglob:
                continue
            ptr = kernel.LockResource(hglob)
            if ptr:
                return ctypes.string_at(ptr, size)
        return None
    finally:
        kernel.FreeLibrary(hmod)


def exe_requires_admin(exe_path: Path) -> bool:
    """`.exe` manifestinde `requireAdministrator` isteniyorsa True döndürür."""
    raw = read_exe_manifest(exe_path)
    return bool(raw and manifest_requires_admin(raw))
