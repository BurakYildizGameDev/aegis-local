"""(W9, ADR 0047 §6) .NET IL'den karşılaştırılan dizge sabitleri."""

from __future__ import annotations

import struct
from pathlib import Path

import pytest

from aegis.static.windows import il

REPO = Path(__file__).resolve().parents[4]
BUGGY = REPO / "tests" / "fixtures" / "windows" / "pe" / "dotnet" / "AegisTargetWin-buggy.dll"
NUMERICS = REPO / "tests" / "fixtures" / "windows" / "pe" / "dotnet" / "System.Numerics.dll"

LDSTR_A = bytes([0x72]) + struct.pack("<I", 0x70000001)
LDSTR_B = bytes([0x72]) + struct.pack("<I", 0x70000002)
CALL_EQ = bytes([0x28]) + struct.pack("<I", 0x0A000001)  # String::op_Equality
CALL_LOG = bytes([0x28]) + struct.pack("<I", 0x0A000002)  # Console::WriteLine
STRINGS = {0x70000001: "boom", 0x70000002: "mesaj"}
CALLS = {0x0A000001: ("System.String", "op_Equality"), 0x0A000002: ("System.Console", "WriteLine")}


def _compared(code: bytes) -> list[str]:
    return list(il.compared_strings(code, STRINGS.get, CALLS.get))


@pytest.mark.parametrize(
    ("code", "count"),
    [
        (bytes([0x2E, 0x05, 0x2A]), 2),  # beq.s (kısa dallanma, 1 bayt)
        (bytes([0x37, 0x05, 0x2A]), 2),  # blt.un.s
        (bytes([0x11, 0x03, 0x2A]), 2),  # ldloc.s
        (bytes([0x8D, 1, 0, 0, 0x01, 0x2A]), 2),  # newarr (4 bayt)
        (bytes([0x8C, 1, 0, 0, 0x01, 0x2A]), 2),  # box
        (bytes([0xDE, 0x02, 0x2A]), 2),  # leave.s
        (bytes([0xDD, 1, 0, 0, 0, 0x2A]), 2),  # leave
        (bytes([0xFE, 0x06, 1, 0, 0, 0x06, 0x2A]), 2),  # ldftn (lambda)
        (bytes([0xFE, 0x16, 1, 0, 0, 0x02, 0x2A]), 2),  # constrained.
        (bytes([0xFE, 0x0C, 1, 0, 0x2A]), 2),  # ldloc (2 bayt)
        (bytes([0x45, 2, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0x2A]), 2),  # switch, 2 hedef
        (bytes([0x21, 0, 0, 0, 0, 0, 0, 0, 0, 0x2A]), 2),  # ldc.i8
    ],
)
def test_decode_operand_sizes(code: bytes, count: int) -> None:
    assert len(il.decode(code)) == count


def test_decode_rejects_invalid_and_truncated() -> None:
    assert il.decode(bytes([0x24])) == []  # tanımsız opcode
    assert il.decode(bytes([0xFE, 0x08])) == []  # tanımsız iki baytlı
    assert il.decode(bytes([0x72, 0x01])) == []  # kesik operand
    assert il.decode(bytes([0x45, 9, 0, 0, 0])) == []  # switch hedefleri eksik


def test_constant_within_window_is_compared() -> None:
    # ldarg.0; ldstr "boom"; call op_Equality
    assert _compared(bytes([0x02]) + LDSTR_A + CALL_EQ + bytes([0x2A])) == ["boom"]
    # ldstr "boom"; call get_X (araya bir çağrı); call op_Equality — pencere içinde
    assert _compared(LDSTR_A + CALL_LOG + CALL_EQ) == ["boom"]


def test_constant_outside_window_or_without_compare_is_ignored() -> None:
    far = LDSTR_A + bytes([0x00] * il.WINDOW) + CALL_EQ  # araya 4 nop: pencerenin dışında
    assert _compared(far) == []
    assert _compared(LDSTR_B + CALL_LOG) == []  # Console.WriteLine karşılaştırma değil


def test_method_body_tiny_and_fat_headers() -> None:
    tiny_code = bytes([0x02, 0x2A])
    image = {0x100: bytes([(len(tiny_code) << 2) | 0x2]) + tiny_code}
    fat_code = bytes([0x00] * 70) + bytes([0x2A])
    image[0x200] = struct.pack("<HHII", 0x3003, 8, len(fat_code), 0) + fat_code

    def read(rva: int, size: int) -> bytes:
        base = max(k for k in image if k <= rva)
        return image[base][rva - base : rva - base + size]

    assert il.method_body(read, 0x100) == tiny_code
    assert il.method_body(read, 0x200) == fat_code
    image[0x300] = bytes([0x00])  # ne tiny ne fat
    assert il.method_body(read, 0x300) is None


def test_compressed_integer() -> None:
    assert il._compressed(bytes([0x03]), 0) == (3, 1)
    assert il._compressed(bytes([0x80, 0x80]), 0) == (0x80, 2)
    assert il._compressed(bytes([0xC0, 0x00, 0x40, 0x00]), 0) == (0x4000, 4)
    assert il._compressed(b"", 0) is None


def test_malformed_assembly_is_ignored() -> None:
    assert il.extract(b"not a managed assembly", "x.dll") == []


@pytest.mark.skipif(not BUGGY.is_file(), reason="AegisTargetWin derlemesi yok")
def test_real_assembly_constants() -> None:
    """Kaynakta karşılaştırılan sabitler (`==`, `Equals`, `StartsWith`, `EndsWith`, `args.Contains`)."""
    found = {c.value: c for c in il.extract(BUGGY.read_bytes(), "AegisTargetWin.dll")}
    expected = {"boom", "--logout", "--self-check", "title", "demo@aegis.test", "aegisnotes://", ".aegisnote"}
    assert expected <= set(found)
    assert all(c.source == "dotnet" for c in found.values())
    assert "NativeForm::RunNative" in found["boom"].where
    assert "{{ email = {0}, password = {1} }}" not in found  # karşılaştırılmayan #US dizgesi girmez


@pytest.mark.skipif(not NUMERICS.is_file(), reason="System.Numerics yok")
def test_reference_assembly_without_bodies() -> None:
    assert il.extract(NUMERICS.read_bytes(), "System.Numerics.dll") == []
