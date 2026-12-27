"""win32.py birim testleri (sahte Win32 DLL'leri ile)."""

from __future__ import annotations

import ctypes
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from aegis.core.errors import DriverError
from aegis.drivers.windows import win32

_GERCEK_ON_MONITOR = win32.on_monitor  # conftest birim testlerinde yamalar


class _FakeUser32:
    def __init__(self, *, fg_hwnd: int = 999, succeed_on: str = "first") -> None:
        self.fg_hwnd = fg_hwnd
        self.succeed_on = succeed_on
        self.calls: list[tuple[Any, ...]] = []
        self.raise_on_bring = False
        self.tids = {999: 200, 100: 300}
        self._fg_attempts = 0
        self.hung = False

    def IsHungAppWindow(self, hwnd: int) -> bool:
        del hwnd
        return self.hung

    def IsIconic(self, hwnd: int) -> bool:
        self.calls.append(("IsIconic", hwnd))
        return False

    def GetAncestor(self, hwnd: int, flags: int) -> int:
        del flags
        return hwnd

    def GetForegroundWindow(self) -> int:
        return self.fg_hwnd

    def GetWindowThreadProcessId(self, hwnd: int, pid_ptr: Any) -> int:
        del pid_ptr
        return self.tids.get(hwnd, 0)

    def SendInput(self, count: int, arr: Any, size: int) -> int:
        del arr, size
        self.calls.append(("SendInput", count))
        return count

    def SetForegroundWindow(self, hwnd: int) -> bool:
        self.calls.append(("SetForegroundWindow", hwnd))
        self._fg_attempts += 1
        attached = any(c[0] == "AttachThreadInput" for c in self.calls)
        switched = any(c[0] == "SwitchToThisWindow" for c in self.calls)
        restored = ("ShowWindowAsync", hwnd, 9) in self.calls
        if (
            self.succeed_on == "first"
            or (self.succeed_on == "attach" and attached)
            or (self.succeed_on == "switch" and switched)
            or (self.succeed_on == "restore" and restored)
        ):
            self.fg_hwnd = hwnd
        return True

    def SwitchToThisWindow(self, hwnd: int, alt_tab: bool) -> None:
        self.calls.append(("SwitchToThisWindow", hwnd, alt_tab))

    def SetWindowPos(
        self, hwnd: int, insert_after: Any, x: int, y: int, cx: int, cy: int, flags: int
    ) -> bool:
        del x, y, cx, cy
        after = getattr(insert_after, "value", insert_after)
        self.calls.append(("SetWindowPos", hwnd, after or 0, flags))
        if self.raise_on_bring and not after:
            raise RuntimeError("bring failed")
        return True

    def AttachThreadInput(self, attach: int, attach_to: int, do_attach: bool) -> bool:
        self.calls.append(("AttachThreadInput", attach, attach_to, do_attach))
        return True

    def ShowWindowAsync(self, hwnd: int, cmd: int) -> bool:
        self.calls.append(("ShowWindowAsync", hwnd, cmd))
        return True


class _FakeKernel32:
    def GetCurrentThreadId(self) -> int:
        return 100


def test_activate_fast_path_skips_fallbacks(monkeypatch: pytest.MonkeyPatch) -> None:
    user = _FakeUser32(succeed_on="first")
    monkeypatch.setattr(win32, "IS_WINDOWS", True)
    monkeypatch.setattr(win32, "_user", lambda: user)
    monkeypatch.setattr(win32, "_kernel", lambda: _FakeKernel32())
    monkeypatch.setattr(win32.time, "sleep", lambda _: None)

    assert win32.activate(100) is True
    assert not any(c[0] == "AttachThreadInput" for c in user.calls)
    assert not any(c[0] == "ShowWindowAsync" for c in user.calls)


def test_activate_already_foreground_sends_no_input(monkeypatch: pytest.MonkeyPatch) -> None:
    # Hedef zaten öndeyse Alt gönderilmez (menü çubuklu uygulamada menü moduna geçirirdi).
    user = _FakeUser32(fg_hwnd=100, succeed_on="never")
    monkeypatch.setattr(win32, "IS_WINDOWS", True)
    monkeypatch.setattr(win32, "_user", lambda: user)
    monkeypatch.setattr(win32, "_kernel", lambda: _FakeKernel32())
    monkeypatch.setattr(win32.time, "sleep", lambda _: None)

    assert win32.activate(100) is True
    assert not any(c[0] in {"SendInput", "SetForegroundWindow"} for c in user.calls)


def test_activate_alt_only_after_first_attempt_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    first = _FakeUser32(succeed_on="first")
    monkeypatch.setattr(win32, "IS_WINDOWS", True)
    monkeypatch.setattr(win32, "_user", lambda: first)
    monkeypatch.setattr(win32, "_kernel", lambda: _FakeKernel32())
    monkeypatch.setattr(win32.time, "sleep", lambda _: None)
    assert win32.activate(100) is True
    assert not any(c[0] == "SendInput" for c in first.calls)

    failing = _FakeUser32(succeed_on="never")
    monkeypatch.setattr(win32, "_user", lambda: failing)
    assert win32.activate(100) is False
    assert [c for c in failing.calls if c[0] == "SendInput"] == [("SendInput", 2)]


def test_activate_attach_thread_input_order_and_always_detaches(monkeypatch: pytest.MonkeyPatch) -> None:
    user = _FakeUser32(succeed_on="attach")
    monkeypatch.setattr(win32, "IS_WINDOWS", True)
    monkeypatch.setattr(win32, "_user", lambda: user)
    monkeypatch.setattr(win32, "_kernel", lambda: _FakeKernel32())
    monkeypatch.setattr(win32.time, "sleep", lambda _: None)

    assert win32.activate(100) is True
    attach_seq = [
        c for c in user.calls if c[0] in {"AttachThreadInput", "SetWindowPos", "SetForegroundWindow"}
    ][3:]
    assert attach_seq == [
        ("AttachThreadInput", 100, 200, True),
        ("AttachThreadInput", 100, 300, True),
        ("SetWindowPos", 100, 0, 0x0001 | 0x0002 | 0x4000),  # HWND_TOP, eşzamansız
        ("SetForegroundWindow", 100),
        ("AttachThreadInput", 100, 300, False),
        ("AttachThreadInput", 100, 200, False),
    ]
    assert not any(c[0] == "ShowWindowAsync" for c in user.calls)

    # Öne getirme hata fırlatsa bile AttachThreadInput(..., False) her durumda çağrılır.
    user2 = _FakeUser32(succeed_on="never")
    user2.raise_on_bring = True
    monkeypatch.setattr(win32, "_user", lambda: user2)
    with pytest.raises(RuntimeError, match="bring failed"):
        win32.activate(100)
    assert ("AttachThreadInput", 100, 300, False) in user2.calls
    assert ("AttachThreadInput", 100, 200, False) in user2.calls


def test_activate_switch_to_this_window_and_zorder_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    user = _FakeUser32(succeed_on="switch")
    monkeypatch.setattr(win32, "IS_WINDOWS", True)
    monkeypatch.setattr(win32, "_user", lambda: user)
    monkeypatch.setattr(win32, "_kernel", lambda: _FakeKernel32())
    monkeypatch.setattr(win32.time, "sleep", lambda _: None)

    assert win32.activate(100) is True
    swp_flags = 0x0001 | 0x0002 | 0x0040 | 0x4000
    # İlk 5: üç SetForegroundWindow denemesi + iş parçacığı yedeğindeki öne getirme (SetWindowPos) ve deneme.
    z_seq = [c for c in user.calls if c[0] in {"SetWindowPos", "SwitchToThisWindow", "SetForegroundWindow"}][
        5:
    ]
    assert z_seq == [
        ("SetWindowPos", 100, ctypes.c_void_p(-1).value, swp_flags),
        ("SetWindowPos", 100, ctypes.c_void_p(-2).value, swp_flags),
        ("SwitchToThisWindow", 100, True),
        ("SetForegroundWindow", 100),
    ]
    assert not any(c[0] == "ShowWindowAsync" for c in user.calls)


def test_activate_minimize_restore_only_touches_target_window(monkeypatch: pytest.MonkeyPatch) -> None:
    user = _FakeUser32(succeed_on="restore")
    monkeypatch.setattr(win32, "IS_WINDOWS", True)
    monkeypatch.setattr(win32, "_user", lambda: user)
    monkeypatch.setattr(win32, "_kernel", lambda: _FakeKernel32())
    monkeypatch.setattr(win32.time, "sleep", lambda _: None)

    assert win32.activate(100) is True
    show_calls = [c for c in user.calls if c[0] == "ShowWindowAsync"]
    assert show_calls == [("ShowWindowAsync", 100, 6), ("ShowWindowAsync", 100, 9)]
    # Yabancı pencere (999) için hiçbir pencere/girdi eylemi yapılmaz.
    assert all(
        c[1] == 100
        for c in user.calls
        if c[0] in {"ShowWindowAsync", "SetForegroundWindow", "SwitchToThisWindow", "SetWindowPos"}
    )

    # Son çare de başarısızsa False döner.
    user_fail = _FakeUser32(succeed_on="never")
    monkeypatch.setattr(win32, "_user", lambda: user_fail)
    assert win32.activate(100) is False


def test_package_family_name_opens_process_handle_and_closes(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[Any, ...]] = []

    class FakeKernel:
        def __init__(self, family: str | None) -> None:
            self.family = family

        def OpenProcess(self, access: int, inherit: bool, pid: int) -> int:
            calls.append(("OpenProcess", access, inherit, pid))
            return 555 if pid != 999 else 0

        def GetPackageFamilyName(self, handle: int, size_ptr: Any, buf: Any) -> int:
            assert handle == 555  # pid değil süreç handle'ı geçilmeli
            calls.append(("GetPackageFamilyName", handle, buf is not None))
            if self.family is None:
                return 15700
            if buf is None:
                size_ptr._obj.value = len(self.family) + 1
                return 122
            buf.value = self.family
            return 0

        def CloseHandle(self, handle: int) -> bool:
            calls.append(("CloseHandle", handle))
            return True

    monkeypatch.setattr(win32, "IS_WINDOWS", True)
    monkeypatch.setattr(win32, "_kernel", lambda: FakeKernel("Microsoft.WindowsCalculator_8wekyb3d8bbwe"))
    assert win32.package_family_name(42) == "Microsoft.WindowsCalculator_8wekyb3d8bbwe"
    assert calls == [
        ("OpenProcess", 0x1000, False, 42),
        ("GetPackageFamilyName", 555, False),
        ("GetPackageFamilyName", 555, True),
        ("CloseHandle", 555),
    ]

    calls.clear()
    monkeypatch.setattr(win32, "_kernel", lambda: FakeKernel(None))
    assert win32.package_family_name(42) is None
    assert ("CloseHandle", 555) in calls
    assert win32.package_family_name(999) is None


@pytest.mark.parametrize("vk", [0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2D, 0x2E])
def test_send_key_events_sets_extended_flag(monkeypatch: pytest.MonkeyPatch, vk: int) -> None:
    captured: list[tuple[int, int, int]] = []

    class FakeUser:
        def MapVirtualKeyW(self, vk: int, kind: int) -> int:
            assert kind == 0  # sanal tuş → tarama kodu
            return vk + 1

        def SendInput(self, count: int, arr: Any, size: int) -> int:
            del size
            for i in range(count):
                ki = arr[i].ki
                captured.append((int(ki.wVk), int(ki.wScan), int(ki.dwFlags)))
            return count

    monkeypatch.setattr(win32, "_user", lambda: FakeUser())
    win32.send_key_events(
        [
            SimpleNamespace(vk=vk, char=0, up=False),
            SimpleNamespace(vk=vk, char=0, up=True),
        ]
    )
    assert captured == [(vk, vk + 1, 0x0001), (vk, vk + 1, 0x0003)]


def test_send_key_events_normal_unicode_and_short_send(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: list[tuple[int, int, int]] = []

    class FakeUser:
        def __init__(self, *, short: bool = False) -> None:
            self.short = short

        def MapVirtualKeyW(self, vk: int, kind: int) -> int:
            assert kind == 0  # sanal tuş → tarama kodu
            return vk + 1

        def SendInput(self, count: int, arr: Any, size: int) -> int:
            del size
            for i in range(count):
                ki = arr[i].ki
                captured.append((int(ki.wVk), int(ki.wScan), int(ki.dwFlags)))
            return 0 if self.short else count

    monkeypatch.setattr(win32, "_user", lambda: FakeUser())
    win32.send_key_events(
        [
            SimpleNamespace(vk=0x41, char=0, up=False),
            SimpleNamespace(vk=0x41, char=0, up=True),
            SimpleNamespace(vk=0, char=ord("ğ"), up=False),
            SimpleNamespace(vk=0, char=ord("ğ"), up=True),
        ]
    )
    assert captured == [
        (0x41, 0x42, 0x0000),
        (0x41, 0x42, 0x0002),
        (0, ord("ğ"), 0x0004),
        (0, ord("ğ"), 0x0006),
    ]

    monkeypatch.setattr(win32, "_user", lambda: FakeUser(short=True))
    with pytest.raises(DriverError, match="SendInput"):
        win32.send_key_events([SimpleNamespace(vk=0x41, char=0, up=False)])


def test_is_screen_locked_cases(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(win32, "IS_WINDOWS", False)
    assert win32.is_screen_locked() is None

    monkeypatch.setattr(win32, "IS_WINDOWS", True)
    closed: list[int] = []

    class FakeUser:
        def __init__(self, *, handle: int = 77, desktop_name: str = "Default") -> None:
            self.handle = handle
            self.desktop_name = desktop_name

        def OpenInputDesktop(self, flags: int, inherit: bool, access: int) -> int:
            del flags, inherit, access
            return self.handle

        def GetUserObjectInformationW(self, hdesk: int, index: int, buf: Any, size: int, needed: Any) -> int:
            del hdesk, index, size, needed
            if not self.desktop_name:
                return 0
            buf.value = self.desktop_name
            return 1

        def CloseDesktop(self, hdesk: int) -> int:
            closed.append(hdesk)
            return 1

    monkeypatch.setattr(win32, "_user", lambda: FakeUser(handle=77, desktop_name="Default"))
    assert win32.is_screen_locked() is False
    assert closed == [77]

    closed.clear()
    monkeypatch.setattr(win32, "_user", lambda: FakeUser(handle=88, desktop_name="Winlogon"))
    assert win32.is_screen_locked() is True
    assert closed == [88]

    monkeypatch.setattr(win32, "_user", lambda: FakeUser(handle=0))
    monkeypatch.setattr(win32, "_last_error", lambda: 5)
    assert win32.is_screen_locked() is True

    monkeypatch.setattr(win32, "_last_error", lambda: 0)
    assert win32.is_screen_locked() is None


def test_send_message_timeout_null(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[Any, ...]] = []

    class FakeUser:
        def __init__(self, result: int) -> None:
            self.result = result

        def SendMessageTimeoutW(
            self,
            hwnd: int,
            msg: int,
            wparam: int,
            lparam: int,
            flags: int,
            timeout: int,
            out_ptr: Any,
        ) -> int:
            del out_ptr
            calls.append((hwnd, msg, wparam, lparam, flags, timeout))
            return self.result

    monkeypatch.setattr(win32, "IS_WINDOWS", True)
    monkeypatch.setattr(win32, "_user", lambda: FakeUser(1))
    assert win32.send_message_timeout_null(42, timeout_ms=5000) is True
    assert calls == [(42, win32.WM_NULL, 0, 0, win32.SMTO_ABORTIFHUNG, 5000)]

    monkeypatch.setattr(win32, "_user", lambda: FakeUser(0))
    assert win32.send_message_timeout_null(42, timeout_ms=5000) is False


def test_manifest_requires_admin_and_read_exe_manifest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    admin_xml = (
        b'\xef\xbb\xbf<?xml version="1.0" encoding="utf-8"?>'
        b"<assembly><trustInfo><security><requestedPrivileges>"
        b'<requestedExecutionLevel level="requireAdministrator" uiAccess="false"/>'
        b"</requestedPrivileges></security></trustInfo></assembly>"
    )
    invoker_xml = '<requestedExecutionLevel level="asInvoker" />'
    commented_vs_template = (
        "<assembly><trustInfo><security><requestedPrivileges>"
        '<!-- <requestedExecutionLevel level="requireAdministrator" uiAccess="false" /> -->'
        '<requestedExecutionLevel level="asInvoker" uiAccess="false" />'
        "</requestedPrivileges></security></trustInfo></assembly>"
    )
    assert win32.manifest_requires_admin(admin_xml) is True
    assert win32.manifest_requires_admin(invoker_xml) is False
    assert win32.manifest_requires_admin(commented_vs_template) is False
    assert win32.manifest_requires_admin(admin_xml.decode("utf-8-sig").encode("utf-16")) is True

    buf = ctypes.create_string_buffer(admin_xml, len(admin_xml))
    calls: list[str] = []

    class FakeKernel:
        def __init__(self, *, found_res: bool = True, boom: bool = False) -> None:
            self.found_res = found_res
            self.boom = boom

        def LoadLibraryExW(self, path: str, hfile: Any, flags: int) -> int:
            del path, hfile
            calls.append(f"load:{flags}")
            return 101

        def FindResourceW(self, hmod: int, name: Any, rtype: Any) -> int:
            del hmod, name, rtype
            calls.append("find")
            return 202 if self.found_res else 0

        def SizeofResource(self, hmod: int, hrsrc: int) -> int:
            del hmod, hrsrc
            if self.boom:
                raise RuntimeError("size failed")
            return len(admin_xml)

        def LoadResource(self, hmod: int, hrsrc: int) -> int:
            del hmod, hrsrc
            return 303

        def LockResource(self, hglob: int) -> int:
            del hglob
            return ctypes.addressof(buf)

        def FreeLibrary(self, hmod: int) -> bool:
            calls.append(f"free:{hmod}")
            return True

    exe = tmp_path / "demo.exe"
    monkeypatch.setattr(win32, "IS_WINDOWS", False)
    assert win32.exe_requires_admin(exe) is False

    monkeypatch.setattr(win32, "IS_WINDOWS", True)
    monkeypatch.setattr(win32, "_kernel", lambda: FakeKernel(found_res=True))
    assert win32.exe_requires_admin(exe) is True
    assert calls == [f"load:{win32.LOAD_LIBRARY_AS_DATAFILE}", "find", "free:101"]

    calls.clear()
    monkeypatch.setattr(win32, "_kernel", lambda: FakeKernel(found_res=False))
    assert win32.exe_requires_admin(exe) is False
    assert calls[-1] == "free:101"

    calls.clear()
    monkeypatch.setattr(win32, "_kernel", lambda: FakeKernel(boom=True))
    with pytest.raises(RuntimeError, match="size failed"):
        win32.read_exe_manifest(exe)
    assert calls[-1] == "free:101"


def test_process_elevated_closes_handles_on_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(win32, "IS_WINDOWS", True)
    closed: list[Any] = []

    class FakeKernel:
        def OpenProcess(self, access: int, inherit: bool, pid: int) -> int:
            del access, inherit, pid
            return 1001

        def CloseHandle(self, handle: Any) -> int:
            closed.append(getattr(handle, "value", handle))
            return 1

    class FakeAdvapi:
        def __init__(self, *, open_ok: bool = True, info_ok: bool = True, raise_info: bool = False) -> None:
            self.open_ok = open_ok
            self.info_ok = info_ok
            self.raise_info = raise_info

        def OpenProcessToken(self, handle: Any, access: int, token_ptr: Any) -> int:
            del handle, access
            if not self.open_ok:
                return 0
            token_ptr._obj.value = 2002
            return 1

        def GetTokenInformation(self, token: Any, cls: int, val_ptr: Any, size: int, ret_ptr: Any) -> int:
            del token, cls, size, ret_ptr
            if self.raise_info:
                raise OSError("boom")
            val_ptr._obj.value = 0
            return 1 if self.info_ok else 0

    monkeypatch.setattr(win32, "_kernel", lambda: FakeKernel())

    # OpenProcessToken başarısız olsa da süreç tutamacı kapatılır.
    monkeypatch.setattr(win32, "_advapi", lambda: FakeAdvapi(open_ok=False))
    assert win32.process_elevated(42) is True
    assert closed == [1001]

    # GetTokenInformation hata fırlatsa da hem belirteç hem süreç tutamacı kapatılır.
    closed.clear()
    monkeypatch.setattr(win32, "_advapi", lambda: FakeAdvapi(raise_info=True))
    assert win32.process_elevated(42) is True
    assert closed == [2002, 1001]

    # Başarılı çağrıda yükseltilmemiş süreç False döner ve her iki tutamaç kapatılır.
    closed.clear()
    monkeypatch.setattr(win32, "_advapi", lambda: FakeAdvapi(open_ok=True, info_ok=True))
    assert win32.process_elevated(42) is False
    assert closed == [2002, 1001]


def test_gui_resources_reads_gdi_user_and_always_closes_handle(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(win32, "IS_WINDOWS", False)
    with pytest.raises(DriverError):
        win32.gui_resources(42)

    monkeypatch.setattr(win32, "IS_WINDOWS", True)
    calls: list[tuple[Any, ...]] = []

    class FakeKernel:
        def OpenProcess(self, access: int, inherit: bool, pid: int) -> int:
            calls.append(("OpenProcess", access, inherit, pid))
            return 777 if pid == 42 else 0

        def CloseHandle(self, handle: int) -> int:
            calls.append(("CloseHandle", handle))
            return 1

    class FakeUser:
        def __init__(self, *, boom: bool = False) -> None:
            self.boom = boom

        def GetGuiResources(self, handle: int, flags: int) -> int:
            calls.append(("GetGuiResources", handle, flags))
            if self.boom:
                raise OSError("gui query failed")
            return 125 if flags == win32.GR_GDIOBJECTS else 48

    monkeypatch.setattr(win32, "_kernel", lambda: FakeKernel())
    monkeypatch.setattr(win32, "_user", lambda: FakeUser())

    assert win32.gui_resources(42) == (125, 48)
    assert calls == [
        ("OpenProcess", win32.PROCESS_QUERY_LIMITED_INFORMATION, False, 42),
        ("GetGuiResources", 777, win32.GR_GDIOBJECTS),
        ("GetGuiResources", 777, win32.GR_USEROBJECTS),
        ("CloseHandle", 777),
    ]

    # Süreç açılamazsa None döner ve CloseHandle çağrılmaz.
    calls.clear()
    assert win32.gui_resources(999) is None
    assert calls == [("OpenProcess", win32.PROCESS_QUERY_LIMITED_INFORMATION, False, 999)]

    # GetGuiResources hata fırlatsa da süreç tutamacı finally içinde kapatılır.
    calls.clear()
    monkeypatch.setattr(win32, "_user", lambda: FakeUser(boom=True))
    with pytest.raises(OSError, match="gui query failed"):
        win32.gui_resources(42)
    assert calls[-1] == ("CloseHandle", 777)


def test_window_info_returns_none_when_window_closes_during_query(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pencere IsWindow denetiminden sonra kapanırsa (iletişim kutusu kapanırken) hata değil None döner."""
    monkeypatch.setattr(win32, "IS_WINDOWS", True)
    alive = iter([True, False])

    class FakeUser:
        def IsWindow(self, hwnd: int) -> bool:
            return next(alive)

    def rect_fails(hwnd: int) -> tuple[int, int, int, int]:
        raise DriverError("GetWindowRect başarısız")

    monkeypatch.setattr(win32, "_user", lambda: FakeUser())
    monkeypatch.setattr(win32, "_pid", lambda hwnd: 42)
    monkeypatch.setattr(win32, "_kernel", lambda: (_ for _ in ()).throw(OSError("yok")))
    monkeypatch.setattr(win32, "_class", lambda hwnd: "WindowsForms10.Window")
    monkeypatch.setattr(win32, "window_rect", rect_fails)
    assert win32.window_info(7) is None

    still = iter([True, True])

    class AliveUser:
        def IsWindow(self, hwnd: int) -> bool:
            return next(still)

    monkeypatch.setattr(win32, "_user", lambda: AliveUser())
    with pytest.raises(DriverError):
        win32.window_info(7)


def test_activate_does_not_touch_hung_window(monkeypatch: pytest.MonkeyPatch) -> None:
    """(W9) Donmuş pencereye girdi kuyruğu bağlanmaz, Z-sırası değiştirilmez (araç da kilitlenebilir)."""
    user = _FakeUser32(succeed_on="never")
    user.hung = True
    monkeypatch.setattr(win32, "IS_WINDOWS", True)
    monkeypatch.setattr(win32, "_user", lambda: user)
    monkeypatch.setattr(win32, "_kernel", lambda: _FakeKernel32())
    monkeypatch.setattr(win32.time, "sleep", lambda _: None)
    assert win32.activate(100) is False
    assert not any(
        c[0] in {"AttachThreadInput", "SetWindowPos", "ShowWindowAsync", "SendInput"} for c in user.calls
    )


def test_activate_times_out_instead_of_hanging(monkeypatch: pytest.MonkeyPatch) -> None:
    """(W9) Öne alma dönmezse araç beklemez: DriverTimeout; takılan çağrı bitene dek yeni deneme yapılmaz."""
    import threading

    from aegis.core.errors import DriverTimeout

    release = threading.Event()
    user = _FakeUser32(succeed_on="never")

    def blocking_set_foreground(hwnd: int) -> bool:
        user.calls.append(("SetForegroundWindow", hwnd))
        release.wait(10)
        return True

    monkeypatch.setattr(user, "SetForegroundWindow", blocking_set_foreground)
    monkeypatch.setattr(win32, "IS_WINDOWS", True)
    monkeypatch.setattr(win32, "_user", lambda: user)
    monkeypatch.setattr(win32, "_kernel", lambda: _FakeKernel32())
    monkeypatch.setattr(win32.time, "sleep", lambda _: None)

    with pytest.raises(DriverTimeout):
        win32.activate(100, timeout_s=0.2)
    calls_before = len(user.calls)
    with pytest.raises(DriverTimeout, match="hâlâ dönmedi"):
        win32.activate(100, timeout_s=0.2)
    assert len(user.calls) == calls_before  # takılan çağrının üstüne yenisi bindirilmedi

    release.set()
    stuck = win32._stuck_activation
    assert stuck is not None
    stuck.join(5)
    ok_user = _FakeUser32(succeed_on="first")
    monkeypatch.setattr(win32, "_user", lambda: ok_user)
    assert win32.activate(100) is True  # takılan çağrı bitince yeniden denenir
    assert win32._stuck_activation is None


@pytest.mark.parametrize(
    ("rect", "beklenen"),
    [
        ((10, 10, 500, 500), (10, 10, 500, 500)),  # sığıyor: dokunulmaz
        ((154, 109, 1144, 700), (34, 109, 1024, 700)),  # sağdan taşıyor
        ((154, 109, 1198, 873), (0, 0, 1024, 720)),  # büyük: taşınır ve küçültülür
        ((-50, 600, 450, 900), (0, 420, 500, 720)),
    ],
)
def test_fitted_rect(rect: tuple[int, int, int, int], beklenen: tuple[int, int, int, int]) -> None:
    assert win32.fitted_rect(rect, (0, 0, 1024, 720)) == beklenen


@pytest.mark.parametrize(("monitorde", "beklenen"), [(True, 100), (False, 0)])
def test_window_at_ignores_windows_outside_every_monitor(
    monkeypatch: pytest.MonkeyPatch, monitorde: bool, beklenen: int
) -> None:
    """(W10) `WindowFromPoint` ekran dışına taşan pencereyi bulur; imleç ise kenara sıkışır."""

    class _Fn:
        def __init__(self, value: int) -> None:
            self.value = value

        def __call__(self, *_args: Any) -> int:
            return self.value

    user = SimpleNamespace(WindowFromPoint=_Fn(100), MonitorFromPoint=_Fn(int(monitorde)))
    monkeypatch.setattr(win32, "IS_WINDOWS", True)
    monkeypatch.setattr(win32, "_user", lambda: user)
    monkeypatch.setattr(win32, "on_monitor", _GERCEK_ON_MONITOR)
    assert win32.window_at(200, 815) == beklenen
