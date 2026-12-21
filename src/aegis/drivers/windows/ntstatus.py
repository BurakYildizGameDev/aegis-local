"""Windows süreç çıkış kodu ve NTSTATUS çözümleme tablosu (saf Python)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

ExitKind = Literal["clean", "rejected", "managed_crash", "native_crash", "abort", "killed", "unknown"]


@dataclass(frozen=True)
class ExitInfo:
    code_hex: str
    name: str
    kind: ExitKind


_TABLE: dict[int, tuple[str, ExitKind]] = {
    0x00000000: ("EXIT_SUCCESS", "clean"),
    0x00000001: ("EXIT_FAILURE", "unknown"),
    0x00000003: ("CRT_ABORT", "abort"),
    0x40010004: ("DBG_TERMINATE_PROCESS", "killed"),
    0x80000003: ("STATUS_BREAKPOINT", "native_crash"),
    0xC0000005: ("STATUS_ACCESS_VIOLATION", "native_crash"),
    0xC0000006: ("STATUS_IN_PAGE_ERROR", "native_crash"),
    0xC000001D: ("STATUS_ILLEGAL_INSTRUCTION", "native_crash"),
    0xC000008C: ("STATUS_ARRAY_BOUNDS_EXCEEDED", "native_crash"),
    0xC0000094: ("STATUS_INTEGER_DIVIDE_BY_ZERO", "native_crash"),
    0xC0000095: ("STATUS_INTEGER_OVERFLOW", "native_crash"),
    0xC0000096: ("STATUS_PRIVILEGED_INSTRUCTION", "native_crash"),
    0xC00000FD: ("STATUS_STACK_OVERFLOW", "native_crash"),
    0xC0000135: ("STATUS_DLL_NOT_FOUND", "unknown"),
    0xC000013A: ("STATUS_CONTROL_C_EXIT", "killed"),
    # ADR 0043 AS-2: DLL başlatma hatası şimdilik unknown (PROCESS_DIED) sayılır.
    0xC0000142: ("STATUS_DLL_INIT_FAILED", "unknown"),
    0xC0000374: ("STATUS_HEAP_CORRUPTION", "native_crash"),
    0xC0000409: ("STATUS_STACK_BUFFER_OVERRUN", "native_crash"),
    # (W9) Pencere yordamında yakalanmayan istisna (üçüncü turda tema değişimi sırasında görüldü)
    0xC000041D: ("STATUS_FATAL_USER_CALLBACK_EXCEPTION", "native_crash"),
    0xC0000417: ("STATUS_INVALID_CRUNTIME_PARAMETER", "native_crash"),
    0xC0000420: ("STATUS_ASSERTION_FAILURE", "native_crash"),
    0xC0000602: ("STATUS_FAIL_FAST_EXCEPTION", "native_crash"),
    0xE0434352: ("CLR_EXCEPTION", "managed_crash"),
    0xE06D7363: ("MSVC_CPP_EXCEPTION", "native_crash"),
}


# (W9) .NET barındırıcısının (apphost/hostfxr) hata kodları: uygulama kodu hiç çalışmadı; geçersiz barındırıcı
# argümanı (ör. `--depsfile` değersiz) ya da eksik çalışma zamanı. Ölüm değil, reddedilen başlatma.
_DOTNET_HOST_ERRORS = range(0x80008080, 0x800080B0)


def describe(code: int) -> ExitInfo:
    """İşaretli veya işaretsiz 32-bit Windows çıkış kodunu `ExitInfo`'ya çevirir."""
    unsigned = int(code) & 0xFFFFFFFF
    code_hex = f"0x{unsigned:08X}"
    if unsigned in _DOTNET_HOST_ERRORS:
        return ExitInfo(code_hex=code_hex, name="DOTNET_HOST_ERROR", kind="rejected")
    name, kind = _TABLE.get(unsigned, ("UNKNOWN", "unknown"))
    return ExitInfo(code_hex=code_hex, name=name, kind=kind)
