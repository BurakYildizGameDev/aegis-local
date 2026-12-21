"""ntstatus.py çıkış kodu tablosu birim testleri."""

from __future__ import annotations

import pytest

from aegis.drivers.windows.ntstatus import ExitInfo, describe


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        (0, ExitInfo("0x00000000", "EXIT_SUCCESS", "clean")),
        (1, ExitInfo("0x00000001", "EXIT_FAILURE", "unknown")),
        (3, ExitInfo("0x00000003", "CRT_ABORT", "abort")),
        (0xC0000005, ExitInfo("0xC0000005", "STATUS_ACCESS_VIOLATION", "native_crash")),
        (-1073741819, ExitInfo("0xC0000005", "STATUS_ACCESS_VIOLATION", "native_crash")),
        (0xC0000409, ExitInfo("0xC0000409", "STATUS_STACK_BUFFER_OVERRUN", "native_crash")),
        (-1073740791, ExitInfo("0xC0000409", "STATUS_STACK_BUFFER_OVERRUN", "native_crash")),
        (0xC00000FD, ExitInfo("0xC00000FD", "STATUS_STACK_OVERFLOW", "native_crash")),
        (-1073741571, ExitInfo("0xC00000FD", "STATUS_STACK_OVERFLOW", "native_crash")),
        (0xC0000374, ExitInfo("0xC0000374", "STATUS_HEAP_CORRUPTION", "native_crash")),
        (-1073740940, ExitInfo("0xC0000374", "STATUS_HEAP_CORRUPTION", "native_crash")),
        (0xC000001D, ExitInfo("0xC000001D", "STATUS_ILLEGAL_INSTRUCTION", "native_crash")),
        (0xC0000094, ExitInfo("0xC0000094", "STATUS_INTEGER_DIVIDE_BY_ZERO", "native_crash")),
        (0x80000003, ExitInfo("0x80000003", "STATUS_BREAKPOINT", "native_crash")),
        (-2147483645, ExitInfo("0x80000003", "STATUS_BREAKPOINT", "native_crash")),
        (0xE0434352, ExitInfo("0xE0434352", "CLR_EXCEPTION", "managed_crash")),
        (-532462766, ExitInfo("0xE0434352", "CLR_EXCEPTION", "managed_crash")),
        (0xC000013A, ExitInfo("0xC000013A", "STATUS_CONTROL_C_EXIT", "killed")),
        (-1073741510, ExitInfo("0xC000013A", "STATUS_CONTROL_C_EXIT", "killed")),
        (0x40010004, ExitInfo("0x40010004", "DBG_TERMINATE_PROCESS", "killed")),
        (0xC0000142, ExitInfo("0xC0000142", "STATUS_DLL_INIT_FAILED", "unknown")),
        (-1073741502, ExitInfo("0xC0000142", "STATUS_DLL_INIT_FAILED", "unknown")),
        (0xE06D7363, ExitInfo("0xE06D7363", "MSVC_CPP_EXCEPTION", "native_crash")),
        (0x12345678, ExitInfo("0x12345678", "UNKNOWN", "unknown")),
        (-42, ExitInfo("0xFFFFFFD6", "UNKNOWN", "unknown")),
    ],
)
def test_describe_codes(code: int, expected: ExitInfo) -> None:
    assert describe(code) == expected


def test_w9_exit_codes() -> None:
    """(W9) .NET barındırıcı hatası ölüm değil reddedilen başlatma; kullanıcı geri çağrısı istisnası çökme."""
    from aegis.drivers.windows.ntstatus import describe

    host = describe(0x80008081)
    assert (host.name, host.kind) == ("DOTNET_HOST_ERROR", "rejected")
    assert describe(0xC000041D).kind == "native_crash"
    assert describe(0xC0000602).kind == "native_crash"
    assert describe(0x80008080 - 1).kind == "unknown"
