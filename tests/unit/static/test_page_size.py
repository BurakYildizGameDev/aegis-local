"""16 KB bellek sayfası kuralı (STATIC-AND-NATIVE-002)."""

from __future__ import annotations

import struct
import zipfile
from pathlib import Path

import pytest

from aegis.static.android_rules.page_size import PAGE, evaluate, load_alignment


def elf(*aligns: int) -> bytes:
    header = b"\x7fELF\x02\x01\x01" + bytes(9) + struct.pack("<HHIQQQI", 3, 183, 1, 0, 64, 0, 0)
    header += struct.pack("<HHHHHH", 64, 56, len(aligns) + 1, 0, 0, 0)
    notes = struct.pack("<IIQQQQQQ", 4, 4, 0, 0, 0, 0, 0, 4)  # PT_NOTE: hizası sayılmaz
    return header + notes + b"".join(struct.pack("<IIQQQQQQ", 1, 5, 0, 0, 0, 0, 0, a) for a in aligns)


def apk(path: Path, libraries: dict[str, bytes], *, stored_at: int | None = None) -> Path:
    """`stored_at`: sıkıştırılmadan, verisi bu konuma gelecek biçimde yazılır (tek kütüphane)."""
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in libraries.items():
            info = zipfile.ZipInfo(name)
            info.compress_type = zipfile.ZIP_DEFLATED
            if stored_at is not None:
                info.compress_type = zipfile.ZIP_STORED
                padding = stored_at - 30 - len(name) - 4
                info.extra = struct.pack("<HH", 0xD935, padding) + bytes(padding)
            archive.writestr(info, data)
    return path


def test_load_alignment() -> None:
    assert load_alignment(elf(PAGE, 0x1000)) == 0x1000
    assert load_alignment(elf(0x10000)) == 0x10000
    assert load_alignment(b"\x7fELF\x01\x01" + bytes(80)) is None  # 32 bit
    assert load_alignment(elf(PAGE)[:70]) is None  # yarım dosya


def test_4k_library_is_reported(tmp_path: Path) -> None:
    path = apk(
        tmp_path / "a.apk",
        {
            "lib/arm64-v8a/libeski.so": elf(0x1000),
            "lib/arm64-v8a/libyeni.so": elf(PAGE),
            "lib/armeabi-v7a/libeski.so": elf(0x1000),
        },
    )
    found = evaluate([path], 36)
    assert found is not None
    assert found.candidate.rule_id == "STATIC-AND-NATIVE-002"
    assert found.location.excerpt == "lib/arm64-v8a/libeski.so (4 KB hizalı)"
    assert "reddedebilir" in found.candidate.description
    older = evaluate([path], 34)
    assert older is not None
    assert "reddedebilir" not in older.candidate.description


@pytest.mark.parametrize(("offset", "reported"), [(PAGE, False), (4096, True)])
def test_stored_library_must_start_on_a_page(tmp_path: Path, offset: int, reported: bool) -> None:
    path = apk(tmp_path / "a.apk", {"lib/x86_64/libx.so": elf(PAGE)}, stored_at=offset)
    assert (evaluate([path], 36) is not None) is reported
    assert evaluate([path], 36, zip_offsets=False) is None


def test_split_part_is_checked_and_broken_part_is_skipped(tmp_path: Path) -> None:
    base = apk(tmp_path / "base.apk", {"classes.dex": b"dex"})
    part = apk(tmp_path / "arm64.apk", {"lib/arm64-v8a/liba.so": elf(0x1000)})
    broken = tmp_path / "x.apk"
    broken.write_bytes(b"bozuk")
    assert evaluate([base], 36) is None
    assert evaluate([base, broken, part], 36) is not None
