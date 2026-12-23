"""Mach-O okuyucu — ADR 0051 §2. Yalnız kuralların kullandığı alanları okur; dış kütüphane istemez.

Bozuk ya da kötü niyetli dosyada istisna sızdırmaz: okunamayan parça `errors`'a yazılır.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field

MAX_SLICES = 20  # Java sınıf dosyası da 0xCAFEBABE ile başlar; orada bu alan sürümdür (en az 45)
MAX_COMMANDS = 10_000
MAX_SYMBOLS = 2_000_000
MAX_NAME = 4096

FAT_MAGIC = b"\xca\xfe\xba\xbe"
FAT_MAGIC_64 = b"\xca\xfe\xba\xbf"
MAGIC_32 = b"\xce\xfa\xed\xfe"
MAGIC_64 = b"\xcf\xfa\xed\xfe"

MH_EXECUTE = 2
MH_PIE = 0x200000
PLATFORMS = {1: "macos", 2: "ios", 3: "tvos", 4: "watchos", 6: "maccatalyst", 7: "ios-simulator"}
CPU_NAMES = {12: "armv7", 0x0100000C: "arm64", 7: "i386", 0x01000007: "x86_64"}

_LC_SYMTAB = 0x2
_LC_DYSYMTAB = 0xB
_LC_DYLIBS = frozenset({0xC, 0x80000018, 0x8000001F})
_LC_CODE_SIGNATURE = 0x1D
_LC_ENCRYPTION = frozenset({0x21, 0x2C})
_LC_VERSION_MIN_IPHONEOS = 0x25
_LC_BUILD_VERSION = 0x32
_SUPERBLOB = 0xFADE0CC0
_ENTITLEMENTS = 0xFADE7171


@dataclass
class MachOSlice:
    """Tek mimarinin özeti."""

    arch: str
    file_type: int
    pie: bool
    data: bytes = b""
    platform: str | None = None
    min_os: str | None = None
    encrypted: bool = False  # App Store şifrelemesi (FairPlay): kod ve dizgeler okunamaz
    imports: frozenset[str] = frozenset()
    libraries: tuple[str, ...] = ()
    entitlements: bytes | None = None  # imzadaki XML plist
    errors: list[str] = field(default_factory=list)

    @property
    def executable(self) -> bool:
        return self.file_type == MH_EXECUTE

    @property
    def swift(self) -> bool:
        return any(lib.rsplit("/", 1)[-1].startswith("libswiftCore") for lib in self.libraries)


def is_macho(head: bytes) -> bool:
    """İlk 8 bayta bakar."""
    if head[:4] in (MAGIC_32, MAGIC_64):
        return True
    return (
        head[:4] in (FAT_MAGIC, FAT_MAGIC_64)
        and len(head) >= 8
        and 0 < int.from_bytes(head[4:8], "big") <= MAX_SLICES
    )


def parse(data: bytes) -> list[MachOSlice]:
    """Dosyadaki bütün mimariler. Mach-O değilse ya da başlık okunamıyorsa boş liste."""
    if not is_macho(data[:8]):
        return []
    if data[:4] in (MAGIC_32, MAGIC_64):
        parsed = _slice(data)
        return [parsed] if parsed else []
    wide = data[:4] == FAT_MAGIC_64
    size = 32 if wide else 20
    out = []
    for index in range(int.from_bytes(data[4:8], "big")):
        entry = data[8 + index * size : 8 + (index + 1) * size]
        if len(entry) < size:
            break
        offset, length = struct.unpack_from(">QQ" if wide else ">II", entry, 8)
        parsed = _slice(data[offset : offset + length])
        if parsed:
            out.append(parsed)
    return out


def _slice(data: bytes) -> MachOSlice | None:
    is64 = data[:4] == MAGIC_64
    header = 32 if is64 else 28
    if data[:4] not in (MAGIC_32, MAGIC_64) or len(data) < header:
        return None
    cpu, _, file_type, count, _, flags = struct.unpack_from("<6I", data, 4)
    out = MachOSlice(
        arch=CPU_NAMES.get(cpu, f"cpu-{cpu:#x}"), file_type=file_type, pie=bool(flags & MH_PIE), data=data
    )
    symtab: tuple[int, int, int, int] | None = None
    undefined: tuple[int, int] | None = None
    libraries: list[str] = []
    offset = header
    for _index in range(min(count, MAX_COMMANDS)):
        try:
            cmd, size = struct.unpack_from("<II", data, offset)
            if size < 8 or offset + size > len(data):
                raise ValueError("komut boyutu")
            if cmd == _LC_SYMTAB:
                symtab = struct.unpack_from("<4I", data, offset + 8)
            elif cmd == _LC_DYSYMTAB:
                undefined = struct.unpack_from("<2I", data, offset + 24)
            elif cmd in _LC_DYLIBS:
                name_at = struct.unpack_from("<I", data, offset + 8)[0]
                libraries.append(_text(data[offset + name_at : offset + size]))
            elif cmd in _LC_ENCRYPTION:
                out.encrypted = struct.unpack_from("<I", data, offset + 16)[0] != 0
            elif cmd == _LC_BUILD_VERSION:
                platform, minimum = struct.unpack_from("<2I", data, offset + 8)
                out.platform, out.min_os = PLATFORMS.get(platform, str(platform)), _version(minimum)
            elif cmd == _LC_VERSION_MIN_IPHONEOS:
                out.platform = out.platform or "ios"
                out.min_os = out.min_os or _version(struct.unpack_from("<I", data, offset + 8)[0])
            elif cmd == _LC_CODE_SIGNATURE:
                start, length = struct.unpack_from("<2I", data, offset + 8)
                out.entitlements = _entitlements(data[start : start + length])
        except (struct.error, ValueError):
            out.errors.append("yükleme komutları bozuk")
            break
        offset += size
    out.libraries = tuple(libraries)
    if symtab:
        try:
            out.imports = _imports(data, is64, symtab, undefined)
        except struct.error:
            out.errors.append("sembol tablosu bozuk")
    return out


def _imports(
    data: bytes, is64: bool, symtab: tuple[int, int, int, int], undefined: tuple[int, int] | None
) -> frozenset[str]:
    symoff, nsyms, stroff, strsize = symtab
    first, count = undefined if undefined and undefined[1] else (0, nsyms)
    entry = struct.Struct("<IBBHQ" if is64 else "<IBBHI")
    count = min(count, MAX_SYMBOLS, max(0, nsyms - first))
    start = symoff + first * entry.size
    table = data[start : start + count * entry.size]
    if len(table) < count * entry.size:
        raise struct.error("sembol tablosu dosyadan taşıyor")
    names = data[stroff : stroff + strsize]
    out = set()
    for strx, kind, _sect, _desc, _value in entry.iter_unpack(table):
        if kind & 0xE0 or kind & 0x0E or not kind & 0x01:  # hata ayıklama, tanımlı ya da yerel sembol
            continue
        if 0 < strx < len(names):
            out.add(_text(names[strx : strx + MAX_NAME]))
    return frozenset(out)


def _entitlements(blob: bytes) -> bytes | None:
    if len(blob) < 12:
        return None
    magic, _, count = struct.unpack_from(">3I", blob, 0)
    if magic != _SUPERBLOB:
        return None
    for index in range(min(count, 64)):
        _, offset = struct.unpack_from(">2I", blob, 12 + index * 8)
        if offset + 8 > len(blob):
            continue
        kind, length = struct.unpack_from(">2I", blob, offset)
        if kind == _ENTITLEMENTS and length >= 8:
            return blob[offset + 8 : offset + length]
    return None


def _text(raw: bytes) -> str:
    return raw.split(b"\0", 1)[0].decode("utf-8", errors="replace")


def _version(value: int) -> str:
    return f"{value >> 16}.{(value >> 8) & 0xFF}"
