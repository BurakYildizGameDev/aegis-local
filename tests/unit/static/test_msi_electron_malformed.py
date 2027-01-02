"""Bozuk/kötü niyetli MSI (OLE/CAB) ve Electron (ASAR) girdileri için birim testleri."""

from __future__ import annotations

import json
import struct
import zlib
from dataclasses import dataclass
from typing import Any

import pytest

from aegis.static.windows import electron
from aegis.static.windows.electron import MAX_ASAR_ENTRIES, MAX_SCRIPT_BYTES, analyze_asar
from aegis.static.windows.model import (
    MAX_CAB_MEMBERS,
    ExtractedFile,
    MsiReport,
)

# [MS-CFB] v3 sabitleri
_OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_SECTOR_SIZE = 512
_MINI_SECTOR_SIZE = 64
_MINI_CUTOFF = 4096
_DIFSECT = 0xFFFFFFFC
_FATSECT = 0xFFFFFFFD
_ENDOFCHAIN = 0xFFFFFFFE
_FREESECT = 0xFFFFFFFF
_NOSTREAM = 0xFFFFFFFF

# MSI tablo/akış adı taban-64 alfabesi ([MS-MSI] / libmsi)
_MSI_ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz._"
_MSI_INDEX = {ch: idx for idx, ch in enumerate(_MSI_ALPHABET)}


@dataclass(frozen=True)
class _OleLayout:
    """Elle üretilmiş minimal OLE dosyasının baytları ve akış konumları."""

    data: bytearray
    dir_index: dict[str, int]
    start_sector: dict[str, int]
    minifat_sector: int | None


def _msi_analyze(data: bytes, rel_path: str) -> MsiReport:
    pytest.importorskip("olefile")
    from aegis.static.windows.msi import analyze_msi

    return analyze_msi(data, rel_path)


def _msi_extract_cab(
    data: bytes,
    rel_path: str,
    *,
    max_members: int | None = None,
    max_total_bytes: int | None = None,
) -> tuple[list[ExtractedFile], list[str]]:
    pytest.importorskip("olefile")
    from aegis.static.windows.msi import extract_cab

    return extract_cab(
        data,
        rel_path,
        max_members=max_members,
        max_total_bytes=max_total_bytes,
    )


def _encode_msi_stream_name(name: str) -> str:
    """MSI akış adını OLE akış adı kodlamasına (base-64 Unicode) çevirir."""
    out: list[str] = []
    pos = 0
    if name.startswith("!"):
        out.append("\u4840")
        pos = 1
    rest = name[pos:]
    idx = 0
    while idx < len(rest):
        if idx + 1 < len(rest) and rest[idx] in _MSI_INDEX and rest[idx + 1] in _MSI_INDEX:
            val = _MSI_INDEX[rest[idx]] + (_MSI_INDEX[rest[idx + 1]] << 6)
            out.append(chr(0x3800 + val))
            idx += 2
        elif rest[idx] in _MSI_INDEX:
            out.append(chr(0x4800 + _MSI_INDEX[rest[idx]]))
            idx += 1
        else:
            out.append(rest[idx])
            idx += 1
    return "".join(out)


def _pack_ole_header(
    *,
    minor_version: int = 0x003E,
    major_version: int = 0x0003,
    byte_order: int = 0xFFFE,
    sector_shift: int = 9,
    mini_sector_shift: int = 6,
    num_fat_sectors: int = 1,
    first_dir_sector: int = 1,
    mini_cutoff: int = _MINI_CUTOFF,
    first_minifat_sector: int = _ENDOFCHAIN,
    num_minifat_sectors: int = 0,
    first_difat_sector: int = _ENDOFCHAIN,
    num_difat_sectors: int = 0,
    difat_first: list[int] | None = None,
) -> bytes:
    """512 baytlık [MS-CFB] v3 başlığı oluşturur."""
    difat = list(difat_first) if difat_first is not None else [0]
    difat_entries = (difat + [_FREESECT] * 109)[:109]
    prefix = struct.pack(
        "<8s16sHHHHH6sIIIIIIIII",
        _OLE_MAGIC,
        b"\x00" * 16,
        minor_version,
        major_version,
        byte_order,
        sector_shift,
        mini_sector_shift,
        b"\x00" * 6,
        0,
        num_fat_sectors,
        first_dir_sector,
        0,
        mini_cutoff,
        first_minifat_sector,
        num_minifat_sectors,
        first_difat_sector,
        num_difat_sectors,
    )
    return prefix + struct.pack("<109I", *difat_entries)


def _pack_dir_entry(
    name: str,
    obj_type: int,
    *,
    left_sid: int = _NOSTREAM,
    right_sid: int = _NOSTREAM,
    child_sid: int = _NOSTREAM,
    start_sector: int = _ENDOFCHAIN,
    stream_size: int = 0,
) -> bytes:
    """128 baytlık [MS-CFB] dizin girdisi oluşturur."""
    if obj_type == 0:
        encoded = b""
        name_len = 0
    else:
        encoded = name.encode("utf-16-le") + b"\x00\x00"
        name_len = len(encoded)
    return struct.pack(
        "<64sHBBIII16sIQQIQ",
        encoded.ljust(64, b"\x00"),
        name_len,
        obj_type,
        1,
        left_sid,
        right_sid,
        child_sid,
        b"\x00" * 16,
        0,
        0,
        0,
        start_sector,
        stream_size,
    )


def _build_ole(streams: list[tuple[str, bytes]]) -> _OleLayout:
    """En çok 3 akışlı geçerli bir [MS-CFB] v3 OLE dosyası oluşturur (sektör 0=FAT, sektör 1=Dizin)."""
    assert len(streams) <= 3
    ordered = sorted(streams, key=lambda item: (len(item[0]), item[0].upper()))

    fat: dict[int, int] = {0: _FATSECT, 1: _ENDOFCHAIN}
    data_sectors: list[bytes] = []
    next_sector = 2

    mini_chunks: list[bytes] = []
    minifat: dict[int, int] = {}

    meta: list[tuple[str, int, int]] = []
    dir_index: dict[str, int] = {}
    start_sector_map: dict[str, int] = {}

    for idx, (name, content) in enumerate(ordered, start=1):
        dir_index[name] = idx
        if len(content) >= _MINI_CUTOFF:
            start = next_sector
            count = (len(content) + _SECTOR_SIZE - 1) // _SECTOR_SIZE
            for part in range(count):
                chunk = content[part * _SECTOR_SIZE : (part + 1) * _SECTOR_SIZE]
                data_sectors.append(chunk.ljust(_SECTOR_SIZE, b"\x00"))
                sec = start + part
                fat[sec] = sec + 1 if part + 1 < count else _ENDOFCHAIN
            next_sector += count
        elif content:
            start = len(mini_chunks)
            count = (len(content) + _MINI_SECTOR_SIZE - 1) // _MINI_SECTOR_SIZE
            for part in range(count):
                chunk = content[part * _MINI_SECTOR_SIZE : (part + 1) * _MINI_SECTOR_SIZE]
                mini_chunks.append(chunk.ljust(_MINI_SECTOR_SIZE, b"\x00"))
                msec = start + part
                minifat[msec] = msec + 1 if part + 1 < count else _ENDOFCHAIN
        else:
            start = _ENDOFCHAIN
        start_sector_map[name] = start
        meta.append((name, start, len(content)))

    minifat_sec: int | None = None
    root_start = _ENDOFCHAIN
    root_size = 0
    if mini_chunks:
        minifat_sec = next_sector
        next_sector += 1
        fat[minifat_sec] = _ENDOFCHAIN
        minifat_entries = [minifat.get(i, _FREESECT) for i in range(128)]
        data_sectors.append(struct.pack("<128I", *minifat_entries))

        mini_blob = b"".join(mini_chunks)
        root_start = next_sector
        root_size = len(mini_blob)
        sec_count = (len(mini_blob) + _SECTOR_SIZE - 1) // _SECTOR_SIZE
        for part in range(sec_count):
            chunk = mini_blob[part * _SECTOR_SIZE : (part + 1) * _SECTOR_SIZE]
            data_sectors.append(chunk.ljust(_SECTOR_SIZE, b"\x00"))
            sec = root_start + part
            fat[sec] = sec + 1 if part + 1 < sec_count else _ENDOFCHAIN
        next_sector += sec_count

    fat_entries = [fat.get(i, _FREESECT) for i in range(128)]
    fat_sector = struct.pack("<128I", *fat_entries)

    dir_entries = [
        _pack_dir_entry(
            "Root Entry",
            5,
            child_sid=1 if meta else _NOSTREAM,
            start_sector=root_start,
            stream_size=root_size,
        )
    ]
    for idx, (name, start, size) in enumerate(meta, start=1):
        dir_entries.append(
            _pack_dir_entry(
                name,
                2,
                right_sid=idx + 1 if idx < len(meta) else _NOSTREAM,
                start_sector=start,
                stream_size=size,
            )
        )
    while len(dir_entries) < 4:
        dir_entries.append(_pack_dir_entry("", 0))
    dir_sector = b"".join(dir_entries)

    header = _pack_ole_header(
        first_minifat_sector=minifat_sec if minifat_sec is not None else _ENDOFCHAIN,
        num_minifat_sectors=1 if minifat_sec is not None else 0,
    )
    raw = bytearray(header + fat_sector + dir_sector + b"".join(data_sectors))
    return _OleLayout(
        data=raw,
        dir_index=dir_index,
        start_sector=start_sector_map,
        minifat_sector=minifat_sec,
    )


def _build_asar_raw(raw_json: bytes, payload: bytes = b"") -> bytes:
    """Ham JSON baytlarından geçerli Chromium Pickle zarflı ASAR baytları oluşturur."""
    pad = (4 - (len(raw_json) % 4)) % 4
    hdr_payload_size = 4 + len(raw_json) + pad
    hdr_pickle = struct.pack("<II", hdr_payload_size, len(raw_json)) + raw_json + (b"\x00" * pad)
    size_pickle = struct.pack("<II", 4, len(hdr_pickle))
    return size_pickle + hdr_pickle + payload


def _build_asar_obj(header: dict[str, Any], payload: bytes = b"") -> bytes:
    """Python sözlüğünden ASAR baytları oluşturur."""
    return _build_asar_raw(json.dumps(header, separators=(",", ":")).encode("utf-8"), payload)


def _build_cab_raw(
    *,
    c_folders: int = 1,
    c_files: int = 1,
    flags: int = 0,
    comp_type: int = 0,
    file_entries: list[tuple[int, int, int, bytes]] | None = None,
    cfdata_blocks: list[tuple[int, int, bytes]] | None = None,
    extra_after_header: bytes = b"",
    coff_files_override: int | None = None,
) -> bytes:
    """[MS-CAB] yapısından doğrudan test CAB baytları üretir."""
    cffiles = b"".join(
        struct.pack("<IIHHHH", cb_file, uoff, i_folder, 0, 0, 0x0080) + name + b"\x00"
        for cb_file, uoff, i_folder, name in (file_entries or [])
    )
    cfdata = b"".join(
        struct.pack("<IHH", 0, cb_data, cb_uncomp) + payload
        for cb_data, cb_uncomp, payload in (cfdata_blocks or [])
    )
    coff_files = 36 + len(extra_after_header) + (8 * c_folders)
    coff_data = coff_files + len(cffiles)
    total_size = coff_data + len(cfdata)
    header = struct.pack(
        "<4sIIIIIBBHHHHH",
        b"MSCF",
        0,
        total_size,
        0,
        coff_files if coff_files_override is None else coff_files_override,
        0,
        3,
        1,
        c_folders,
        c_files,
        flags,
        0,
        0,
    )
    folders = b"".join(
        struct.pack("<IHH", coff_data, len(cfdata_blocks or []), comp_type) for _ in range(c_folders)
    )
    return header + extra_after_header + folders + cffiles + cfdata


# ---------------------------------------------------------------------- MSI / OLE: kesik ve bozuk başlıklar


def test_msi_minimal_ole_baseline_parses_string_pool() -> None:
    """Elle üretilen minimal OLE/MSI dizge havuzu temiz biçimde ayrıştırılır."""
    pool_name = _encode_msi_stream_name("!_StringPool")
    data_name = _encode_msi_stream_name("!_StringData")
    # UTF-8 (65001 = 0xFDE9), bayrak=0, 1. dizge uzunluğu=9, refcount=1
    pool = struct.pack("<HHHH", 65001, 0, 9, 1)
    layout = _build_ole([(pool_name, pool), (data_name, b"OrnekUrun")])

    report = _msi_analyze(bytes(layout.data), "temiz.msi")
    assert report.skipped == []
    assert report.strings == ["OrnekUrun"]


@pytest.mark.parametrize("cut_len", [8, 64, 76, 511])
def test_msi_truncated_ole_header_below_512_bytes(cut_len: int) -> None:
    """512 baytlık OLE başlığı tamamlanmadan kesilen dosya istisna atmaz ve atlanır."""
    layout = _build_ole([])
    report = _msi_analyze(bytes(layout.data[:cut_len]), f"kesik-{cut_len}.msi")

    assert report.files == []
    assert report.properties == {}
    assert report.skipped


@pytest.mark.parametrize(
    ("label", "offset", "fmt", "value"),
    [
        ("huge_sector_shift", 0x1E, "<H", 0x001E),
        ("tiny_sector_shift", 0x1E, "<H", 0x0003),
        ("dir_sector_past_eof", 0x30, "<I", 99_999),
        ("fat_sector_past_eof", 0x4C, "<I", 99_999),
    ],
)
def test_msi_corrupt_ole_header_fields_skipped(
    label: str,
    offset: int,
    fmt: str,
    value: int,
) -> None:
    """Geçersiz bayt sırası, sürüm, sektör boyutu veya sınır dışı sektör ofseti güvenle atlanır."""
    pool_name = _encode_msi_stream_name("!_StringPool")
    data_name = _encode_msi_stream_name("!_StringData")
    layout = _build_ole([(pool_name, struct.pack("<HHHH", 65001, 0, 4, 1)), (data_name, b"test")])
    struct.pack_into(fmt, layout.data, offset, value)

    report = _msi_analyze(bytes(layout.data), f"{label}.msi")
    assert report.files == []
    assert report.skipped


@pytest.mark.parametrize(
    ("pool_bytes", "data_bytes", "cols_bytes"),
    [
        (b"\x00\x00", b"abc", None),  # 4 bayttan kısa _StringPool başlığı
        (struct.pack("<HHHH", 65001, 0, 0, 1) + b"\x05\x00", b"abc", None),  # kesik uzun dizge
        (struct.pack("<HHHH", 65001, 0, 50, 1), b"kisa", None),  # _StringData kesik
        (struct.pack("<HHHH", 65001, 0, 4, 1) + b"\xaa\xbb", b"test", None),  # hizasız son
        (struct.pack("<HHHH", 65001, 0, 4, 1), b"test", b"\x01\x02\x03\x04\x05"),  # bozuk _Columns
    ],
)
def test_msi_corrupt_internal_streams_recorded_in_skipped(
    pool_bytes: bytes,
    data_bytes: bytes,
    cols_bytes: bytes | None,
) -> None:
    """Bozuk/kesik _StringPool, _StringData ve _Columns akışları hata fırlatmadan skipped'e yazılır."""
    streams: list[tuple[str, bytes]] = [
        (_encode_msi_stream_name("!_StringPool"), pool_bytes),
        (_encode_msi_stream_name("!_StringData"), data_bytes),
    ]
    if cols_bytes is not None:
        streams.append((_encode_msi_stream_name("!_Columns"), cols_bytes))
    layout = _build_ole(streams)

    report = _msi_analyze(bytes(layout.data), "bozuk-tablo.msi")
    assert report.skipped


# ---------------------------------------------------------------------- MSI / OLE: döngüsel sektör zincirleri


@pytest.mark.parametrize("cycle_pairs", [[(1, 1)], [(1, 2), (2, 1)]])
def test_msi_cyclic_directory_fat_chain_terminates(cycle_pairs: list[tuple[int, int]]) -> None:
    """Dizin akışında kendi kendine veya 2 sektörlük FAT döngüsü sonsuz döngüye girmeden biter."""
    layout = _build_ole([])
    # Sektör 2 olarak boş bir dizin sektörü daha ekle
    layout.data.extend(b"\x00" * _SECTOR_SIZE)
    for sec, nxt in cycle_pairs:
        struct.pack_into("<I", layout.data, _SECTOR_SIZE + sec * 4, nxt)

    report = _msi_analyze(bytes(layout.data), "dir-dongu.msi")
    assert report.files == []
    assert report.skipped


@pytest.mark.parametrize("self_loop", [True, False])
def test_msi_cyclic_stream_fat_chain_terminates(self_loop: bool) -> None:
    """Büyük akışın FAT zincirindeki döngü asılı kalmadan sonlanır ve atlanır."""
    pool_name = _encode_msi_stream_name("!_StringPool")
    data_name = _encode_msi_stream_name("!_StringData")
    # 4096 bayt → düzenli FAT kullanır; 1. dizge 500 bayt isterken _StringData 4 bayttır
    pool_payload = struct.pack("<HHHH", 65001, 0, 500, 1).ljust(_MINI_CUTOFF, b"\x00")
    layout = _build_ole([(pool_name, pool_payload), (data_name, b"abcd")])

    start = layout.start_sector[pool_name]
    pool_dir_off = 2 * _SECTOR_SIZE + layout.dir_index[pool_name] * 128
    # 100 KB beyan ederek 1 FAT sektörünün (64 KB) ötesine taşırmayı zorla
    struct.pack_into("<Q", layout.data, pool_dir_off + 0x78, 100_000)

    if self_loop:
        struct.pack_into("<I", layout.data, _SECTOR_SIZE + start * 4, start)
    else:
        struct.pack_into("<I", layout.data, _SECTOR_SIZE + start * 4, start + 1)
        struct.pack_into("<I", layout.data, _SECTOR_SIZE + (start + 1) * 4, start)

    report = _msi_analyze(bytes(layout.data), "fat-dongu.msi")
    assert report.files == []
    assert report.skipped


def test_msi_cyclic_difat_sector_chain_terminates() -> None:
    """DIFAT sektör zincirindeki döngü (1 → 2 → 1) sonsuz döngüye girmeden atlanır."""
    header = _pack_ole_header(
        num_fat_sectors=110,
        first_dir_sector=3,
        first_difat_sector=1,
        num_difat_sectors=32,
        difat_first=[0],
    )
    fat_sector = struct.pack(
        "<128I",
        _FATSECT,
        _DIFSECT,
        _DIFSECT,
        _ENDOFCHAIN,
        *([_FREESECT] * 124),
    )
    difat_sec_1 = struct.pack("<127II", *([_FREESECT] * 127), 2)
    difat_sec_2 = struct.pack("<127II", *([_FREESECT] * 127), 1)
    dir_sector = _pack_dir_entry("Root Entry", 5) + (_pack_dir_entry("", 0) * 3)
    raw = header + fat_sector + difat_sec_1 + difat_sec_2 + dir_sector

    report = _msi_analyze(raw, "difat-dongu.msi")
    assert report.files == []
    assert report.skipped


def test_msi_cyclic_minifat_chain_terminates() -> None:
    """MiniFAT zincirindeki döngü (0 → 1 → 0) küçük akışta sonsuz döngüye girmeden atlanır."""
    pool_name = _encode_msi_stream_name("!_StringPool")
    data_name = _encode_msi_stream_name("!_StringData")
    # 512 bayt < 4096 → MiniFAT kullanır; 1. dizge 511 bayt isterken _StringData 4 bayttır
    pool_payload = struct.pack("<HHHH", 65001, 0, 511, 1).ljust(512, b"\x00")
    layout = _build_ole([(pool_name, pool_payload), (data_name, b"abcd")])
    assert layout.minifat_sector is not None

    minifat_off = (layout.minifat_sector + 1) * _SECTOR_SIZE
    mstart = layout.start_sector[pool_name]
    struct.pack_into("<I", layout.data, minifat_off + mstart * 4, mstart + 1)
    struct.pack_into("<I", layout.data, minifat_off + (mstart + 1) * 4, mstart)

    report = _msi_analyze(bytes(layout.data), "minifat-dongu.msi")
    assert report.files == []
    assert report.skipped


def test_msi_cyclic_directory_sibling_tree_terminates() -> None:
    """Dizin ağacındaki kardeş düğüm döngüsü (1 ↔ 2) sonsuz özyinelemeye girmeden biter."""
    layout = _build_ole([("ak1", b"1111"), ("ak2", b"2222")])
    dir_base = 2 * _SECTOR_SIZE
    entry1_off = dir_base + 128
    entry2_off = dir_base + 256
    struct.pack_into("<I", layout.data, entry1_off + 0x48, 2)
    struct.pack_into("<I", layout.data, entry2_off + 0x48, 1)

    report = _msi_analyze(bytes(layout.data), "agac-dongu.msi")
    assert report.files == []
    assert report.skipped


# ---------------------------------------------------------------------- MSI / CAB: aşırı boyut ve bozuk CAB


def test_msi_stream_declaring_huge_size_in_tiny_ole_skipped() -> None:
    """Küçük OLE dosyasında ~2 GB boyut beyan eden akış bellek tüketmeden kesik sayılır."""
    pool_name = _encode_msi_stream_name("!_StringPool")
    data_name = _encode_msi_stream_name("!_StringData")
    pool_payload = struct.pack("<HHHH", 65001, 0, 4, 1).ljust(_MINI_CUTOFF, b"\x00")
    layout = _build_ole([(pool_name, pool_payload), (data_name, b"test")])

    pool_dir_off = 2 * _SECTOR_SIZE + layout.dir_index[pool_name] * 128
    struct.pack_into("<Q", layout.data, pool_dir_off + 0x78, 0x7FFF0000)

    report = _msi_analyze(bytes(layout.data), "dev-akis.msi")
    assert report.files == []
    assert report.skipped


def test_cab_real_member_and_byte_limits_rejected_before_extraction() -> None:
    """CAB üye sayısı (>20000), dosya boyutu (>2 GB) ve klasör ofseti açmadan reddedilir."""
    too_many = _build_cab_raw(c_folders=1, c_files=MAX_CAB_MEMBERS + 1)
    files1, skipped1 = _msi_extract_cab(too_many, "cok-uye.msi")
    assert files1 == []
    assert skipped1

    huge_file = _build_cab_raw(
        c_folders=1,
        c_files=1,
        file_entries=[(0xFFFFFFFF, 0, 0, b"dev.bin")],
    )
    files2, skipped2 = _msi_extract_cab(huge_file, "dev-dosya.msi")
    assert files2 == []
    assert skipped2

    huge_offset = _build_cab_raw(
        c_folders=1,
        c_files=1,
        file_entries=[(16, 0xFFFFFF00, 0, b"ofset.bin")],
    )
    files3, skipped3 = _msi_extract_cab(huge_offset, "dev-ofset.msi")
    assert files3 == []
    assert skipped3


def test_cab_malformed_headers_compression_and_deflate_errors() -> None:
    """Kesik başlık, ayrılmış alan taşması, çok ciltli/desteklenmeyen sıkıştırma ve bozuk deflate atlanır."""
    short_cab = b"MSCF" + b"\x00" * 10
    files, skipped = _msi_extract_cab(short_cab, "kisa.cab")
    assert files == []
    assert skipped

    # _CFHDR_RESERVE_PRESENT (0x0004): ayrılmış başlık alanı CAB sonunu aşıyor
    bad_reserve = _build_cab_raw(
        c_folders=1,
        c_files=0,
        flags=0x0004,
        extra_after_header=struct.pack("<HBB", 200, 0, 0),
    )
    files, skipped = _msi_extract_cab(bad_reserve, "rezerv.cab")
    assert files == []
    assert skipped

    # _CFHDR_PREV_CABINET (0x0001) ve _CFHDR_NEXT_CABINET (0x0002): NUL sonlandırıcı yok
    for flag in (0x0001, 0x0002):
        bad_vol = _build_cab_raw(c_folders=0, c_files=0, flags=flag, extra_after_header=b"EX")
        files, skipped = _msi_extract_cab(bad_vol, "cilt.cab")
        assert files == []
        assert skipped

    # Geçersiz coffFiles (başlık içine veya sonuna işaret ediyor)
    for bad_off in (12, 9999):
        bad_coff = _build_cab_raw(
            c_folders=1,
            c_files=1,
            file_entries=[(1, 0, 0, b"a.txt")],
            coff_files_override=bad_off,
        )
        files, skipped = _msi_extract_cab(bad_coff, "coff.cab")
        assert files == []
        assert skipped

    # Çok ciltli üye (iFolder = 0xFFFD) ve aralık dışı klasör dizini (iFolder = 5)
    for bad_folder in (0xFFFD, 5):
        bad_idx = _build_cab_raw(
            c_folders=1,
            c_files=1,
            file_entries=[(1, 0, bad_folder, b"a.txt")],
        )
        files, skipped = _msi_extract_cab(bad_idx, "klasor.cab")
        assert files == []
        assert skipped

    # Quantum (2), bilinmeyen sıkıştırma (9) ve geçersiz LZX penceresi (14 << 8 | 3)
    for comp_type in (2, 9, (14 << 8) | 3):
        bad_comp = _build_cab_raw(
            c_folders=1,
            c_files=1,
            comp_type=comp_type,
            file_entries=[(4, 0, 0, b"a.txt")],
            cfdata_blocks=[(4, 4, b"ABCD")],
        )
        files, skipped = _msi_extract_cab(bad_comp, "sikistirma.cab")
        assert files == []
        assert skipped

    # Bozuk MSZIP deflate akışı (geçerli 'CK' imzasından sonra geçersiz bitler)
    corrupt_deflate = _build_cab_raw(
        c_folders=1,
        c_files=1,
        comp_type=1,
        file_entries=[(4, 0, 0, b"a.txt")],
        cfdata_blocks=[(6, 16, b"CK\xff\xff\xff\xff")],
    )
    files, skipped = _msi_extract_cab(corrupt_deflate, "deflate.cab")
    assert files == []
    assert skipped

    # MSZIP gerçek açılmış boyut beyan edilen cbUncomp'tan küçük (4 != 64)
    comp = zlib.compressobj(zlib.Z_DEFAULT_COMPRESSION, zlib.DEFLATED, -15)
    mszip_chunk = b"CK" + comp.compress(b"test") + comp.flush()
    short_uncomp = _build_cab_raw(
        c_folders=1,
        c_files=1,
        comp_type=1,
        file_entries=[(4, 0, 0, b"a.txt")],
        cfdata_blocks=[(len(mszip_chunk), 64, mszip_chunk)],
    )
    files, skipped = _msi_extract_cab(short_uncomp, "eksik-uncomp.cab")
    assert files == []
    assert skipped


# ---------------------------------------------------------------------- Electron / ASAR: yol geçişi


@pytest.mark.parametrize(
    "unsafe_name",
    [
        "..\\evil.js",
        "sub/../../evil.js",
        "sub\\..\\evil.js",
        "/etc/passwd.js",
        "\\Windows\\System32\\evil.js",
        "C:/Windows/evil.js",
        "C:\\Windows\\evil.js",
        ".",
        "",
        "dir//evil.js",
    ],
)
def test_asar_path_traversal_variants_skipped_while_safe_sibling_scanned(unsafe_name: str) -> None:
    """Klasör dışına çıkan veya mutlak ASAR yolları atlanırken geçerli kardeş betik taranır."""
    safe_src = b"new BrowserWindow({ webPreferences: { nodeIntegration: true } });"
    evil_src = b"new BrowserWindow({ webPreferences: { webSecurity: false } });"
    payload = safe_src + evil_src
    asar = _build_asar_obj(
        {
            "files": {
                unsafe_name: {"size": len(evil_src), "offset": str(len(safe_src))},
                "safe.js": {"size": len(safe_src), "offset": "0"},
            }
        },
        payload,
    )

    report = analyze_asar(asar, "app.asar")
    assert [path for path, _ in report.scripts] == ["safe.js"]
    assert len(report.skipped) == 1
    assert [f.candidate.rule_id for f in report.findings] == ["STATIC-WIN-013"]


def test_asar_nested_parent_dir_and_symlink_not_extracted() -> None:
    """İç içe '..' dizini reddedilir; sembolik bağlantı girdileri izlenmeden atlanır."""
    payload = b"const x = 1;"
    asar = _build_asar_obj(
        {
            "files": {
                "sub": {
                    "files": {
                        "..": {
                            "files": {
                                "escape.js": {"size": len(payload), "offset": "0"},
                            }
                        }
                    }
                },
                "link.js": {"link": "../../outside.js"},
            }
        },
        payload,
    )

    report = analyze_asar(asar, "nested-trav.asar")
    assert report.scripts == []
    assert report.findings == []
    assert report.skipped


# ---------------------------------------------------------------------- Electron / ASAR: aşırı boyutlar


@pytest.mark.parametrize(
    "header_bytes",
    [
        struct.pack("<IIII", 4, 0xFFFFFFFF, 16, 2) + b"{}\x00\x00",  # dev hdr_pickle_size
        struct.pack("<IIII", 4, 4, 4, 0),  # hdr_pickle_size < 8
        struct.pack("<IIII", 4, 16, 2, 0) + b"\x00" * 8,  # hdr_payload_size < 4
        struct.pack("<IIII", 4, 12, 12, 2) + b"{}\x00\x00",  # hdr_payload_size > hdr_pickle_size - 4
        struct.pack("<IIII", 4, 12, 8, 8) + b"{}\x00\x00",  # json_len > hdr_payload_size - 4
    ],
)
def test_asar_invalid_or_oversized_pickle_header_rejected(header_bytes: bytes) -> None:
    """Tutarsız veya aşırı büyük ASAR Pickle başlık boyutları bellek ayırmadan reddedilir."""
    report = analyze_asar(header_bytes, "bozuk-pickle.asar")
    assert report.scripts == []
    assert report.skipped


def test_asar_entry_count_exceeding_max_limit_stops_safely() -> None:
    """MAX_ASAR_ENTRIES sınırını aşan arşiv girdi sayısı sınırı bildirip durur."""
    files = {f"f{i}.bin": {"size": 0, "offset": "0"} for i in range(MAX_ASAR_ENTRIES + 1)}
    asar = _build_asar_obj({"files": files})

    report = analyze_asar(asar, "cok-girdi.asar")
    assert report.scripts == []
    assert any(str(MAX_ASAR_ENTRIES) in note for note in report.skipped)


def test_asar_single_script_above_16mb_limit_skipped_while_small_script_kept() -> None:
    """16 MB sınırını 1 bayt aşan tek betik atlanır; aynı arşivdeki küçük betik okunur."""
    small_js = b"const ok=1;"
    oversized = MAX_SCRIPT_BYTES + 1
    payload = small_js + (b" " * (oversized - len(small_js)))
    asar = _build_asar_obj(
        {
            "files": {
                "huge.js": {"size": oversized, "offset": "0"},
                "ok.js": {"size": len(small_js), "offset": "0"},
            }
        },
        payload,
    )

    report = analyze_asar(asar, "dev-betik.asar")
    assert report.scripts == [("ok.js", "const ok=1;")]
    assert any("16 MB" in note for note in report.skipped)


def test_asar_overlapping_scripts_capped_by_total_scan_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Aynı ofsete işaret eden çakışan betikler toplam tarama sınırını aşınca kesilir ve tek not yazar."""
    monkeypatch.setattr(electron, "MAX_STRING_SCAN_BYTES", 1024)
    chunk = b"a" * 512
    asar = _build_asar_obj(
        {
            "files": {
                "a.js": {"size": 512, "offset": "0"},
                "b.js": {"size": 512, "offset": "0"},
                "c.js": {"size": 512, "offset": "0"},
                "d.js": {"size": 512, "offset": "0"},
            }
        },
        chunk,
    )

    report = analyze_asar(asar, "cakisan.asar")
    assert [path for path, _ in report.scripts] == ["a.js", "b.js"]
    assert len(report.skipped) == 1


# ---------------------------------------------------------------------- Electron / ASAR: bozuk JSON ve düğüm


@pytest.mark.parametrize(
    ("label", "raw_json"),
    [
        ("truncated_json", b'{"files": {"a.js": '),
        ("empty_json", b""),
        ("invalid_utf8", b'{"files": {"\xff\xfe.js": {}}}'),
        ("json_array", b"[]"),
        ("json_null", b"null"),
        ("missing_files", b'{"version": 1}'),
        ("files_not_object", b'{"files": ["a.js"]}'),
        ("deeply_nested_json", (b'{"a":' * 2000) + b"1" + (b"}" * 2000)),
    ],
)
def test_asar_malformed_json_headers_skipped(label: str, raw_json: bytes) -> None:
    """Bozuk sözdizimli, geçersiz UTF-8, nesne olmayan veya aşırı derin JSON başlığı atlanır."""
    report = analyze_asar(_build_asar_raw(raw_json), f"{label}.asar")
    assert report.scripts == []
    assert report.findings == []
    assert report.skipped


def test_asar_invalid_node_types_and_bounds_skipped_without_blocking_valid_script() -> None:
    """Geçersiz düğüm/ofset/boyut girdileri atlanırken aynı arşivdeki geçerli betik çıkarılır."""
    good = b"const safe = true;"
    asar = _build_asar_obj(
        {
            "files": {
                "bad_node.js": ["not", "a", "dict"],
                "bad_dir": {"files": "not-a-dict"},
                "neg_size.js": {"size": -5, "offset": "0"},
                "bool_size.js": {"size": True, "offset": "0"},
                "str_size.js": {"size": "10", "offset": "0"},
                "bool_offset.js": {"size": 1, "offset": False},
                "nan_offset.js": {"size": 1, "offset": "abc"},
                "neg_offset.js": {"size": 4, "offset": "-4"},
                "huge_offset.js": {"size": 4, "offset": str(2**63)},
                "huge_size.js": {"size": 2**63, "offset": "0"},
                "good.js": {"size": len(good), "offset": "0"},
            }
        },
        good,
    )

    report = analyze_asar(asar, "bozuk-dugum.asar")
    assert report.scripts == [("good.js", "const safe = true;")]
    assert len(report.skipped) == 10


def test_asar_json_oversized_integer_does_not_raise_value_error() -> None:
    """JSON başlığındaki 4300 basamaktan uzun tam sayı istisna yerine skipped üretmelidir."""
    raw_json = b'{"files":{"big.js":{"size":' + (b"9" * 5000) + b',"offset":"0"}}}'
    report = analyze_asar(_build_asar_raw(raw_json), "dev-tamsayi.asar")
    assert report.scripts == []
    assert report.skipped
