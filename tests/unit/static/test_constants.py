"""Fuzz sözlüğü: DEX karşılaştırmaları ve ELF `.rodata` (ADR 0034)."""

from __future__ import annotations

import struct

import pytest

from aegis.core.hints import InputConstant
from aegis.static.android_apk import _dictionary
from aegis.static.android_rules.code import Instr, MethodIR
from aegis.static.android_rules.constants import MAX_LIBRARY_STRINGS, compared, native, rodata_strings
from aegis.static.secrets import SecretScanner, load_patterns


def elf(*texts: str, wide: bool = True) -> bytes:
    """En küçük geçerli ELF: boş bölüm, `.rodata`, bölüm adları."""
    body = b"".join(t.encode("latin-1") + b"\x00" for t in texts)
    names = b"\x00.rodata\x00.shstrtab\x00"
    head = 64
    table = head + len(body) + len(names)
    layout, entry = ("<IIQQQQ", 64) if wide else ("<IIIIII", 40)
    sections = [(0, 0, 0, 0, 0, 0), (1, 1, 2, 0, head, len(body)), (9, 3, 0, 0, head + len(body), len(names))]
    header = bytearray(head)
    header[:6] = b"\x7fELF" + bytes([2 if wide else 1, 1])
    struct.pack_into("<Q" if wide else "<I", header, 0x28 if wide else 0x20, table)
    struct.pack_into("<HHH", header, 0x3A if wide else 0x2E, entry, 3, 2)
    packed = b"".join(struct.pack(layout, *s).ljust(entry, b"\x00") for s in sections)
    return bytes(header) + body + names + packed


@pytest.mark.parametrize("wide", [True, False])
def test_rodata(wide: bool) -> None:
    assert rodata_strings(elf("boom", "ab", "log: %d", "boom", wide=wide)) == ["boom", "log: %d"]


@pytest.mark.parametrize("size", range(0, 64 + 5 + 19 + 192, 7))
def test_broken_library_is_ignored(size: int) -> None:
    assert rodata_strings(elf("boom")[:size]) in ([], ["boom"])
    assert rodata_strings(b"\x7fELF\x02\x01" + b"\xff" * size) == []


def test_native_prefers_single_words_and_skips_noise() -> None:
    libs = {
        "lib/x86_64/libapp.so": elf("baska"),
        "lib/arm64-v8a/libapp.so": elf(
            "app", "gizli komut", "reset!", "(J[FI)I", "com/x/Native", "uzunluk=%d", "Java_com_x_f", "boom"
        ),
        "lib/arm64-v8a/libsqlite3.so": elf("SELECT"),
        "lib/arm64-v8a/libengine.so": elf(*(f"metin{n}" for n in range(MAX_LIBRARY_STRINGS + 1))),
        "assets/lib.so": elf("varlik"),
    }
    found = native(libs, libs.__getitem__)
    assert [c.value for c in found] == ["boom", "reset!", "gizli komut"]
    assert found[0].where == "lib/arm64-v8a/libapp.so"


def method(*instrs: tuple[str, str]) -> MethodIR:
    return MethodIR("Lcom/x/A;", "f", "()V", tuple(Instr(*i) for i in instrs))


def test_compared_strings() -> None:
    equals = "Ljava/lang/String;->equals(Ljava/lang/Object;)Z"
    found = compared(
        [
            method(("const-string", 'v1, "debug-menu"'), ("invoke-virtual", f"v0, v1, {equals}")),
            method(("const-string", 'v0, "sabit-solda"'), ("invoke-virtual", f"v0, v2, {equals}")),
            method(("const-string", 'v1, "yalniz-log"'), ("invoke-static", "v0, v1, Landroid/util/Log;->d(")),
            method(("const-string", 'v1, "x"'), ("invoke-virtual", f"v0, v1, {equals}")),
        ]
    )
    assert [(c.value, c.source) for c in found] == [("debug-menu", "dex"), ("sabit-solda", "dex")]


def test_dictionary_never_contains_secrets() -> None:
    """Denenen girdiler olay günlüğüne açık yazılır."""
    aws = "AKIA" + "QZ7RTW3NPLX5VB2K"
    found = [InputConstant(value=v, source="dex") for v in (aws, f"key={aws}", "boom")]
    found.append(InputConstant(value="boom", source="native"))
    kept = _dictionary(found, SecretScanner(load_patterns()))
    assert [(c.value, c.source) for c in kept] == [("boom", "dex")]
