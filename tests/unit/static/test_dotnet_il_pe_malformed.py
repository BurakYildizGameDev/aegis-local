"""Bozuk/kötü niyetli PE ve ECMA-335 (.NET/IL) ikili parçaları için sağlamlık testleri."""

from __future__ import annotations

import datetime as dt
import importlib.util
import struct
from typing import Any

import pytest

from aegis.static.windows import dotnet, il
from aegis.static.windows.model import MAX_BUNDLE_ENTRY_BYTES, PeReport

TODAY = dt.date(2026, 12, 19)

_HAS_PE_DEPS = all(importlib.util.find_spec(m) is not None for m in ("pefile", "asn1crypto"))
_HAS_DNFILE = importlib.util.find_spec("dnfile") is not None
_NEED_PE = pytest.mark.skipif(not _HAS_PE_DEPS, reason="pefile/asn1crypto (--extra windows) kurulu değil")
_NEED_DNFILE = pytest.mark.skipif(not _HAS_DNFILE, reason="dnfile (--extra windows) kurulu değil")

# PE veri dizini indisleri (Microsoft PE/COFF belirtimi)
_DIR_IMPORT = 1
_DIR_RESOURCE = 2
_DIR_SECURITY = 4
_DIR_LOAD_CONFIG = 10
_DIR_COM_DESCRIPTOR = 14


def _analyze_pe(data: bytes, rel_path: str) -> PeReport:
    """`pe.analyze_pe` çağrısını `--extra windows` yüklü olduğunda yapar."""
    from aegis.static.windows.pe import analyze_pe

    return analyze_pe(data, rel_path, today=TODAY)


# ---------------------------------------------------------------- PE ve ECMA-335 ikili kurucuları
def _align(size: int, alignment: int) -> int:
    return ((size + alignment - 1) // alignment) * alignment if size > 0 else alignment


def _pad4(data: bytes) -> bytes:
    rem = len(data) % 4
    return data if rem == 0 else data + b"\x00" * (4 - rem)


def _rule_ids(findings: list[Any]) -> set[str]:
    return {f.candidate.rule_id for f in findings}


def _encode_7bit_int(value: int) -> bytes:
    out = bytearray()
    while value >= 0x80:
        out.append((value & 0x7F) | 0x80)
        value >>= 7
    out.append(value)
    return bytes(out)


def _encode_lp_str(text: str) -> bytes:
    raw = text.encode("utf-8")
    return _encode_7bit_int(len(raw)) + raw


def _encode_us_entry(text: str) -> bytes:
    """ECMA-335 II.24.2.4 uyarınca `#US` yığın girdisi (sıkıştırılmış boy + UTF-16LE + bayrak)."""
    utf16 = text.encode("utf-16-le")
    term = b"\x01" if any(ord(ch) > 0x7F for ch in text) else b"\x00"
    payload = utf16 + term
    length = len(payload)
    if length < 0x80:
        prefix = bytes([length])
    elif length < 0x4000:
        prefix = struct.pack(">H", 0x8000 | length)
    else:
        prefix = struct.pack(">I", 0xC0000000 | length)
    return prefix + payload


def _build_minimal_pe(
    *,
    section_data: bytes = b"",
    data_dirs: dict[int, tuple[int, int]] | None = None,
    e_lfanew: int = 0x40,
    machine: int = 0x014C,
    characteristics: int = 0x0102,
    dll_characteristics: int = 0x8540,
    num_sections: int | None = None,
    num_rva_and_sizes: int = 16,
    extra_tail: bytes = b"",
) -> bytes:
    """Tek `.text` bölümlü (RVA 0x1000, dosya ofseti 0x200) en küçük PE32 görüntüsü."""
    raw_size = _align(len(section_data), 0x200)
    virt_size = max(len(section_data), 1)
    size_of_image = 0x1000 + _align(virt_size, 0x1000)

    dos = bytearray(0x40)
    dos[0:2] = b"MZ"
    struct.pack_into("<I", dos, 0x3C, e_lfanew)

    pe_sig = b"PE\x00\x00"
    sec_count = 1 if num_sections is None else num_sections
    coff = struct.pack("<HHIIIHH", machine, sec_count, 0, 0, 0, 0xE0, characteristics)

    opt_std = struct.pack("<HBBIIIIII", 0x010B, 0, 0, raw_size, 0, 0, 0, 0x1000, 0x2000)
    opt_win = struct.pack(
        "<IIIHHHHHHIIIIHHIIIIII",
        0x00400000,
        0x1000,
        0x200,
        4,
        0,
        0,
        0,
        4,
        0,
        0,
        size_of_image,
        0x200,
        0,
        3,
        dll_characteristics,
        0x100000,
        0x1000,
        0x100000,
        0x1000,
        0,
        num_rva_and_sizes,
    )
    dirs = bytearray(16 * 8)
    for idx, (rva, size) in (data_dirs or {}).items():
        if 0 <= idx < 16:
            struct.pack_into("<II", dirs, idx * 8, rva, size)

    sec_hdr = struct.pack(
        "<8sIIIIIIHHI",
        b".text\x00\x00\x00",
        virt_size,
        0x1000,
        raw_size,
        0x200,
        0,
        0,
        0,
        0,
        0x60000020,
    )

    headers = bytes(dos) + pe_sig + coff + opt_std + opt_win + bytes(dirs) + sec_hdr
    padded_headers = headers.ljust(0x200, b"\x00")
    padded_section = section_data.ljust(raw_size, b"\x00")
    return padded_headers + padded_section + extra_tail


def _build_minimal_clr_pe(
    *,
    il_code: bytes | None = None,
    method_body_raw: bytes | None = None,
    method_rva_override: int | None = None,
    cor20_flags: int = 0x00000001,
    cor20_metadata_override: tuple[int, int] | None = None,
    com_dir_override: tuple[int, int] | None = None,
    bsjb_signature: bytes = b"BSJB",
    bsjb_version_len_override: int | None = None,
    bsjb_stream_count_override: int | None = None,
    us_heap_override: bytes | None = None,
    us_stream_header_override: tuple[int, int] | None = None,
    tilde_row_count_override: dict[int, int] | None = None,
    include_typedef: bool = True,
) -> bytes:
    """ECMA-335 II.24-25'e göre en küçük CLR (.NET) PE32 derlemesi kurar."""
    if method_body_raw is not None:
        body_bytes = method_body_raw
    else:
        default_il = (
            b"\x72" + struct.pack("<I", 0x70000001) + b"\x28" + struct.pack("<I", 0x0A000001) + b"\x2a"
        )
        code = default_il if il_code is None else il_code
        body_bytes = bytes([(len(code) << 2) | 0x02]) + code
    body_padded = _pad4(body_bytes)
    method_rva = 0x1048 if method_rva_override is None else method_rva_override

    strings_buf = bytearray(b"\x00")
    str_off: dict[str, int] = {}
    for text in ("TestAsm", "System", "String", "op_Equality", "App", "Program", "Check", "System.Runtime"):
        str_off[text] = len(strings_buf)
        strings_buf.extend(text.encode("utf-8") + b"\x00")
    strings_stream = _pad4(bytes(strings_buf))

    us_stream = _pad4(b"\x00" + _encode_us_entry("secret") if us_heap_override is None else us_heap_override)
    guid_stream = b"\x00" * 16
    blob_stream = _pad4(b"\x00\x03\x00\x00\x01")

    tables: list[tuple[int, bytes]] = [
        (0x00, struct.pack("<HHHHH", 0, str_off["TestAsm"], 1, 0, 0)),
        (0x01, struct.pack("<HHH", (1 << 2) | 2, str_off["String"], str_off["System"])),
    ]
    if include_typedef:
        tables.append((0x02, struct.pack("<IHHHHH", 0, str_off["Program"], str_off["App"], 0, 1, 1)))
    tables.extend(
        [
            (0x06, struct.pack("<IHHHHH", method_rva, 0, 0x0016, str_off["Check"], 1, 1)),
            (0x0A, struct.pack("<HHH", (1 << 3) | 1, str_off["op_Equality"], 1)),
            (0x20, struct.pack("<IHHHHIHHH", 0x8004, 1, 0, 0, 0, 0, 0, str_off["TestAsm"], 0)),
            (0x23, struct.pack("<HHHHIHHHH", 8, 0, 0, 0, 0, 0, str_off["System.Runtime"], 0, 0)),
        ]
    )

    valid_mask = 0
    row_counts: list[int] = []
    table_bodies = bytearray()
    overrides = tilde_row_count_override or {}
    for tid, row_bytes in tables:
        valid_mask |= 1 << tid
        row_counts.append(overrides.get(tid, 1))
        table_bodies.extend(row_bytes)

    tilde_hdr = struct.pack("<IBBBBQQ", 0, 2, 0, 0, 1, valid_mask, 0)
    tilde_counts = struct.pack(f"<{len(row_counts)}I", *row_counts)
    tilde_stream = _pad4(tilde_hdr + tilde_counts + bytes(table_bodies))

    version_bytes = b"v4.0.30319\x00\x00"
    ver_len = len(version_bytes) if bsjb_version_len_override is None else bsjb_version_len_override
    streams: list[tuple[bytes, bytes]] = [
        (b"#~\x00\x00", tilde_stream),
        (b"#Strings\x00\x00\x00\x00", strings_stream),
        (b"#US\x00", us_stream),
        (b"#GUID\x00\x00\x00", guid_stream),
        (b"#Blob\x00\x00\x00", blob_stream),
    ]
    stream_count = len(streams) if bsjb_stream_count_override is None else bsjb_stream_count_override
    root_prefix = (
        bsjb_signature
        + struct.pack("<HHII", 1, 1, 0, ver_len)
        + version_bytes
        + struct.pack("<HH", 0, stream_count)
    )
    headers_size = sum(8 + len(name) for name, _ in streams)
    cursor = len(root_prefix) + headers_size
    stream_headers = bytearray()
    stream_payloads = bytearray()
    for name, payload in streams:
        if name == b"#US\x00" and us_stream_header_override is not None:
            off, sz = us_stream_header_override
        else:
            off, sz = cursor, len(payload)
        stream_headers.extend(struct.pack("<II", off, sz) + name)
        stream_payloads.extend(payload)
        cursor += len(payload)
    metadata_blob = root_prefix + bytes(stream_headers) + bytes(stream_payloads)

    md_off = 0x48 + len(body_padded)
    md_rva, md_size = (
        (0x1000 + md_off, len(metadata_blob)) if cor20_metadata_override is None else cor20_metadata_override
    )
    cor20 = struct.pack(
        "<IHHIIIIIIIIIIIIIIII",
        72,
        2,
        5,
        md_rva,
        md_size,
        cor20_flags,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
    )
    section_data = cor20 + body_padded + metadata_blob
    com_dir = (0x1000, 72) if com_dir_override is None else com_dir_override
    return _build_minimal_pe(section_data=section_data, data_dirs={_DIR_COM_DESCRIPTOR: com_dir})


def _build_manifest_resource_section(
    manifest_bytes: bytes,
    *,
    data_rva_override: int | None = None,
    data_size_override: int | None = None,
) -> bytes:
    """RT_MANIFEST (24) için 3 düzeyli PE kaynak ağacı (RVA 0x1000 tabanlı) kurar."""
    lvl1 = struct.pack("<IIHHHH", 0, 0, 0, 0, 0, 1) + struct.pack("<II", 24, 0x80000018)
    lvl2 = struct.pack("<IIHHHH", 0, 0, 0, 0, 0, 1) + struct.pack("<II", 1, 0x80000030)
    lvl3 = struct.pack("<IIHHHH", 0, 0, 0, 0, 0, 1) + struct.pack("<II", 1033, 0x00000048)
    data_rva = 0x1058 if data_rva_override is None else data_rva_override
    data_size = len(manifest_bytes) if data_size_override is None else data_size_override
    leaf = struct.pack("<IIII", data_rva, data_size, 0, 0)
    return lvl1 + lvl2 + lvl3 + leaf + manifest_bytes


# ---------------------------------------------------------------- PE bozuk başlık ve dizin testleri
@_NEED_PE
@pytest.mark.parametrize(
    ("label", "payload"),
    [
        ("oob_lfanew.exe", _build_minimal_pe(e_lfanew=0x7FFFFFFF)),
        ("zero_lfanew.exe", _build_minimal_pe(e_lfanew=0)),
        ("trunc_after_sig.exe", _build_minimal_pe()[:0x44]),
        ("trunc_coff.exe", _build_minimal_pe()[:0x50]),
        ("trunc_opt_hdr.exe", _build_minimal_pe()[:0x70]),
    ],
)
def test_pe_invalid_lfanew_and_truncated_headers_skipped(label: str, payload: bytes) -> None:
    """Sınır dışı e_lfanew ve kesik PE başlıkları çökmeden skipped listesine yazılır."""
    report = _analyze_pe(payload, label)
    assert report.findings == []
    assert len(report.skipped) == 1
    assert label in report.skipped[0]


@_NEED_PE
def test_pe_excessive_section_count_and_rva_sizes_does_not_hang() -> None:
    """Aşırı büyük bölüm sayısı ve veri dizini sayımı PE çözümleyicisini kilitlemez."""
    many_sections = _build_minimal_pe(num_sections=0xFFFF)
    rep_sec = _analyze_pe(many_sections, "many_sec.exe")
    assert rep_sec.machine == "x86" or len(rep_sec.skipped) >= 1

    huge_rva_sizes = _build_minimal_pe(num_rva_and_sizes=0xFFFFFFFF)
    rep_dirs = _analyze_pe(huge_rva_sizes, "huge_dirs.exe")
    assert rep_dirs.machine == "x86" or len(rep_dirs.skipped) >= 1


@_NEED_PE
def test_pe_cyclic_resource_directory_terminates() -> None:
    """Kendine dönen döngüsel PE kaynak dizini sonsuz döngüye girmeden sonlanır."""
    cyclic_res = struct.pack("<IIHHHH", 0, 0, 0, 0, 0, 1) + struct.pack("<II", 24, 0x80000000)
    data = _build_minimal_pe(
        section_data=cyclic_res,
        data_dirs={_DIR_RESOURCE: (0x1000, len(cyclic_res))},
    )
    report = _analyze_pe(data, "cyclic_res.exe")
    assert "STATIC-WIN-010" not in _rule_ids(report.findings)


@_NEED_PE
def test_pe_manifest_oob_oversized_truncated_utf16_and_valid_utf16() -> None:
    """Bozuk/sınır dışı/aşırı büyük manifest girdileri atlanır; geçerli UTF-16LE yakalanır."""
    admin_xml = '<requestedExecutionLevel level="requireAdministrator" uiAccess="false" />'
    valid_utf16 = b"\xff\xfe" + admin_xml.encode("utf-16-le")
    sec_valid = _build_manifest_resource_section(valid_utf16)
    pe_valid = _build_minimal_pe(
        section_data=sec_valid,
        data_dirs={_DIR_RESOURCE: (0x1000, len(sec_valid))},
    )
    assert "STATIC-WIN-010" in _rule_ids(_analyze_pe(pe_valid, "admin_u16.exe").findings)

    sec_oob = _build_manifest_resource_section(b"", data_rva_override=0x7FFFFFFF, data_size_override=64)
    pe_oob = _build_minimal_pe(section_data=sec_oob, data_dirs={_DIR_RESOURCE: (0x1000, len(sec_oob))})
    assert "STATIC-WIN-010" not in _rule_ids(_analyze_pe(pe_oob, "oob_man.exe").findings)

    sec_big = _build_manifest_resource_section(valid_utf16, data_size_override=2 * 1024 * 1024)
    pe_big = _build_minimal_pe(section_data=sec_big, data_dirs={_DIR_RESOURCE: (0x1000, len(sec_big))})
    assert "STATIC-WIN-010" not in _rule_ids(_analyze_pe(pe_big, "big_man.exe").findings)

    sec_odd = _build_manifest_resource_section(b"\xff\xfe<")
    pe_odd = _build_minimal_pe(section_data=sec_odd, data_dirs={_DIR_RESOURCE: (0x1000, len(sec_odd))})
    assert "STATIC-WIN-010" not in _rule_ids(_analyze_pe(pe_odd, "odd_u16.exe").findings)


@_NEED_PE
@pytest.mark.parametrize(
    ("label", "cert_tail", "sec_offset_override", "sec_size_override"),
    [
        ("zero_dwlen.exe", struct.pack("<IHH", 0, 0x0200, 2) + b"\x00" * 8, None, None),
        ("short_dwlen.exe", struct.pack("<IHH", 7, 0x0200, 2) + b"\x00" * 8, None, None),
        ("huge_dwlen.exe", struct.pack("<IHH", 0xFFFFFFFF, 0x0200, 2) + b"\x00" * 8, None, None),
        ("trunc_sec_size.exe", b"\x10\x00\x00\x00", None, 4),
        ("oob_sec_off.exe", b"\x00" * 16, 0x00100000, 32),
        ("zero_sec_off.exe", b"\x00" * 16, 0, 32),
        ("non_pkcs7_type.exe", struct.pack("<IHH", 16, 0x0200, 1) + b"\x00" * 8, None, None),
        ("unaligned_dwlen.exe", struct.pack("<IHH", 9, 0x0200, 2) + b"\x30" + b"\x00" * 7, None, None),
        ("huge_der_len.exe", struct.pack("<IHH", 14, 0x0200, 2) + b"\x30\x84\x7f\xff\xff\xff", None, None),
    ],
)
def test_pe_malformed_win_certificate_never_loops_or_crashes(
    label: str,
    cert_tail: bytes,
    sec_offset_override: int | None,
    sec_size_override: int | None,
) -> None:
    """Bozuk WIN_CERTIFICATE ve ASN.1 uzunlukları sonsuz döngüye girmez, skipped'e düşer."""
    sec_off = 0x400 if sec_offset_override is None else sec_offset_override
    sec_size = len(cert_tail) if sec_size_override is None else sec_size_override
    data = _build_minimal_pe(
        data_dirs={_DIR_SECURITY: (sec_off, sec_size)},
        extra_tail=cert_tail,
    )
    report = _analyze_pe(data, label)
    assert report.signed is True
    assert "STATIC-WIN-016" not in _rule_ids(report.findings)
    assert len(report.skipped) >= 1


@_NEED_PE
def test_pe_malformed_com_load_config_and_import_directories() -> None:
    """Sınır dışı COM, LoadConfig ve Import dizinleri çökmeden güvenli varsayılanlara düşer."""
    oob_com = _build_minimal_pe(data_dirs={_DIR_COM_DESCRIPTOR: (0x7FFFFFFF, 72)})
    rep_oob_com = _analyze_pe(oob_com, "oob_com.dll")
    assert rep_oob_com.is_dotnet is True
    assert rep_oob_com.il_only is False

    short_com = _build_minimal_pe(
        section_data=b"\x00" * 16,
        data_dirs={_DIR_COM_DESCRIPTOR: (0x1000, 12)},
    )
    assert _analyze_pe(short_com, "short_com.dll").il_only is False

    trunc_com_file = _build_minimal_pe(
        section_data=b"\x00" * 20,
        data_dirs={_DIR_COM_DESCRIPTOR: (0x1000, 72)},
    )[:0x20A]
    assert _analyze_pe(trunc_com_file, "trunc_com.dll").il_only is False

    oob_cfg_imp = _build_minimal_pe(
        dll_characteristics=0x4140,
        data_dirs={
            _DIR_LOAD_CONFIG: (0x7FFFFFFF, 0x100),
            _DIR_IMPORT: (0x7FFFFFFF, 0x100),
        },
    )
    rep_cfg = _analyze_pe(oob_cfg_imp, "oob_cfg.exe")
    assert "STATIC-WIN-004" in _rule_ids(rep_cfg.findings)
    assert "STATIC-WIN-009" not in _rule_ids(rep_cfg.findings)


@_NEED_PE
@pytest.mark.parametrize("offset", [-1, 0x400 + 40, 0x7FFFFFFF])
def test_pe_bundle_signature_invalid_offsets_not_detected(offset: int) -> None:
    """Negatif veya dosya sonu/dışındaki paket başlık ofseti has_bundle=False verir."""
    tail = struct.pack("<q", offset) + dotnet.BUNDLE_SIGNATURE
    data = _build_minimal_pe(extra_tail=tail)
    assert _analyze_pe(data, "bad_bundle_off.exe").has_bundle is False


# ---------------------------------------------------------------- .NET CLR ve tek dosya paketi testleri
@_NEED_DNFILE
def test_dotnet_minimal_ecmas335_pe_baseline() -> None:
    """Elle kurulan en küçük ECMA-335 PE derlemesi ad, #US ve AssemblyRef değerlerini verir."""
    data = _build_minimal_clr_pe()
    report = dotnet.analyze_dotnet(data, "minimal.dll")
    assert report.assembly_name == "TestAsm"
    assert report.user_strings == ["secret"]
    assert report.skipped == []
    assert dotnet.assembly_refs(data) == ["System.Runtime"]


@_NEED_DNFILE
@pytest.mark.parametrize(
    ("label", "kwargs"),
    [
        ("oob_com.dll", {"com_dir_override": (0x7FFFFFFF, 72)}),
        ("oob_md.dll", {"cor20_metadata_override": (0x7FFFFFFF, 0x100)}),
        ("bad_bsjb.dll", {"bsjb_signature": b"XXXX"}),
        ("huge_verlen.dll", {"bsjb_version_len_override": 0x7FFFFFFF}),
        ("huge_streams.dll", {"bsjb_stream_count_override": 0xFFFF}),
        ("oob_us_stream.dll", {"us_stream_header_override": (0x7FFFFFFF, 0x7FFFFFFF)}),
    ],
)
def test_dotnet_malformed_clr_metadata_root_and_streams(
    label: str,
    kwargs: dict[str, Any],
) -> None:
    """Bozuk BSJB üst veri kökü ve sınır dışı akışlar çökmeden ve takılmadan işlenir."""
    data = _build_minimal_clr_pe(**kwargs)
    report = dotnet.analyze_dotnet(data, label)
    assert isinstance(report.user_strings, list)
    assert isinstance(dotnet.assembly_refs(data), list)


@_NEED_DNFILE
@pytest.mark.parametrize(
    ("label", "row_overrides", "include_typedef"),
    [
        ("huge_assembly_rows.dll", {0x20: 0x0FFFFFFF}, True),
        ("huge_asmref_rows.dll", {0x23: 0x0FFFFFFF}, True),
        ("huge_methoddef_rows.dll", {0x06: 0x00020000}, False),
    ],
)
def test_dotnet_excessive_tilde_row_counts_do_not_hang(
    label: str,
    row_overrides: dict[int, int],
    include_typedef: bool,
) -> None:
    """#~ tablo başlığında aşırı büyük satır sayısı bildiren küçük dosya takılmaz ve çökmez."""
    data = _build_minimal_clr_pe(
        tilde_row_count_override=row_overrides,
        include_typedef=include_typedef,
    )
    report = dotnet.analyze_dotnet(data, label)
    assert isinstance(report.skipped, list)
    assert isinstance(dotnet.assembly_refs(data), list)
    assert isinstance(il.extract(data, label), list)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (b"", []),
        (b"\x00", []),
        (b"\x00\x80", []),
        (b"\x00\xc0\x00\x01", []),
        (b"\x00\xe0\x00\x00\x00", []),
        (b"\x00\xff\x01\x02", []),
        (b"\x00\xdf\xff\xff\xff" + b"A" * 16, []),
        (b"\x00" * 64, []),
        (b"\x00\x01\x00", []),
        (b"\x00" + _encode_us_entry("ok") + b"\x40" + b"X" * 4, ["ok"]),
    ],
)
def test_dotnet_malformed_us_heap_encodings(raw: bytes, expected: list[str]) -> None:
    """Kesik, geçersiz önekli veya aşırı uzun `#US` yığınları güvenle durur."""
    assert dotnet._parse_us_heap(raw) == expected


def test_dotnet_us_heap_unpaired_surrogate_does_not_raise() -> None:
    """Eşleşmemiş UTF-16 vekil çifti içeren `#US` yığını hata fırlatmaz."""
    surrogate = b"\x00\x03\x00\xd8\x00"
    parsed = dotnet._parse_us_heap(surrogate)
    assert len(parsed) == 1


@_NEED_DNFILE
def test_dotnet_embedded_truncated_us_heap_keeps_valid_prefix() -> None:
    """Derlemeye gömülü kesik `#US` yığını geçerli önek dizgesini döndürür ve çökmez."""
    truncated_us = b"\x00" + _encode_us_entry("alpha") + b"\xdf\xff\xff\xff"
    data = _build_minimal_clr_pe(us_heap_override=truncated_us)
    report = dotnet.analyze_dotnet(data, "trunc_us.dll")
    assert report.user_strings == ["alpha"]


@pytest.mark.parametrize(
    ("blob", "expected"),
    [
        (b"\x01\x00\x01\x01\x00", False),
        (b"\x01\x00\x07\x01\x00\x00\x00", False),
        (struct.pack("<HI", 0x0001, 0x0107), True),
        (struct.pack("<HI", 0x0001, 0x0002), False),
        (struct.pack("<HIHH", 0x0001, 0x0100, 1, 0), True),
    ],
)
def test_dotnet_debuggable_blob_odd_lengths_and_fallback(blob: bytes, expected: bool) -> None:
    """Tek uzunluklu ve NumNamed'sız int32 DebuggableAttribute blokları doğru çözülür."""
    assert dotnet.decode_debuggable_blob(blob) is expected


def _wrap_trailing_bundle(header_bytes: bytes, prefix: bytes = b"STUB") -> bytes:
    """Paket imzasını başa, başlık baytlarını dosya sonuna yerleştirir."""
    hdr_off = len(prefix) + 8 + len(dotnet.BUNDLE_SIGNATURE)
    return prefix + struct.pack("<q", hdr_off) + dotnet.BUNDLE_SIGNATURE + header_bytes


@pytest.mark.parametrize(
    ("label", "payload"),
    [
        ("early_sig.exe", b"\x00\x00" + dotnet.BUNDLE_SIGNATURE),
        ("major_zero.exe", _wrap_trailing_bundle(struct.pack("<IIi", 0, 0, 0) + _encode_lp_str("id"))),
        ("neg_count.exe", _wrap_trailing_bundle(struct.pack("<IIi", 6, 0, -1) + _encode_lp_str("id"))),
        ("overlong_7bit_id.exe", _wrap_trailing_bundle(struct.pack("<IIi", 6, 0, 0) + b"\x80" * 8)),
        (
            "trunc_v6_meta.exe",
            _wrap_trailing_bundle(struct.pack("<IIi", 6, 0, 0) + _encode_lp_str("id") + b"\x00" * 10),
        ),
        (
            "trunc_entry_path.exe",
            _wrap_trailing_bundle(
                struct.pack("<IIi", 6, 0, 1)
                + _encode_lp_str("id")
                + b"\x00" * 40
                + struct.pack("<qqqB", 0, 4, 0, 1)
                + _encode_7bit_int(200)
                + b"ab"
            ),
        ),
        (
            "trunc_entry_table.exe",
            _wrap_trailing_bundle(
                struct.pack("<IIi", 6, 0, 2)
                + _encode_lp_str("id")
                + b"\x00" * 40
                + struct.pack("<qqqB", -1, 4, 0, 1)
                + _encode_lp_str("a" * 30)
                + b"\x00" * 10
            ),
        ),
    ],
)
def test_dotnet_bundle_malformed_headers_and_7bit_overflow(label: str, payload: bytes) -> None:
    """Erken imza, geçersiz sürüm/sayım, aşırı 7-bit uzunluk ve kesik tablo reddedilir."""
    report = dotnet.analyze_dotnet(payload, label)
    assert report.bundle_entries == []
    assert len(report.skipped) >= 1


@pytest.mark.parametrize(
    "bad_path",
    ["../escape.dll", "sub/../../escape.dll", "C:\\Windows\\evil.dll", "", "/"],
)
def test_dotnet_bundle_path_traversal_and_invalid_paths_rejected(bad_path: str) -> None:
    """Tek dosya paketindeki yol geçişi, sürücü harfi ve boş yol girdileri çıkarılmaz."""
    entry_hdr = struct.pack("<qqqB", 0, 4, 0, 1) + _encode_lp_str(bad_path)
    body = struct.pack("<IIi", 6, 0, 1) + _encode_lp_str("id") + b"\x00" * 40 + entry_hdr
    report = dotnet.analyze_dotnet(_wrap_trailing_bundle(body), "trav.exe")
    assert report.bundle_entries == []
    assert len(report.skipped) == 1


@pytest.mark.parametrize(
    ("label", "prefix", "offset", "size", "comp_size"),
    [
        ("neg_offset.exe", b"DATA", -1, 4, 0),
        ("neg_size.exe", b"DATA", 0, -5, 0),
        ("neg_comp.exe", b"DATA", 0, 4, -2),
        ("over_max_bytes.exe", b"DATA", 0, MAX_BUNDLE_ENTRY_BYTES + 1, 0),
        ("oob_comp.exe", b"DATA", 0, 16, 99_999),
        # Son blok (BFINAL=1, BTYPE=00), LEN=8, NLEN=~8, ama yalnızca 3 bayt veri var (not eof)
        ("trunc_deflate.exe", b"\x01\x08\x00\xf7\xffabc", 0, 8, 8),
    ],
)
def test_dotnet_bundle_malformed_entry_bounds_and_truncated_deflate(
    label: str,
    prefix: bytes,
    offset: int,
    size: int,
    comp_size: int,
) -> None:
    """Negatif alanlar, boyut sınırı aşımı ve eksik DEFLATE akışı atlanır."""
    entry = struct.pack("<qqqB", offset, size, comp_size, 1) + _encode_lp_str("app.dll")
    body = struct.pack("<IIi", 6, 0, 1) + _encode_lp_str("id") + b"\x00" * 40 + entry
    report = dotnet.analyze_dotnet(_wrap_trailing_bundle(body, prefix=prefix), label)
    assert report.bundle_entries == []
    assert len(report.skipped) == 1


# ---------------------------------------------------------------- IL çözücü ve çıkarıcı testleri
@pytest.mark.parametrize(
    "code",
    [
        b"",
        b"\xfe",
        b"\xfe\x06\x01\x02",
        b"\xfe\x09\x00",
        b"\xfe\x12",
        b"\x2b",
        b"\x28\x01\x00",
        b"\x21\x00\x00\x00\x00",
        b"\x23\x00\x00\x00",
        b"\x45\x01\x00",
        b"\x45" + struct.pack("<I", 0xFFFFFFFF),
        b"\x45" + struct.pack("<I", 0x40000000),
    ],
)
def test_il_decode_switch_overflow_and_truncated_operands(code: bytes) -> None:
    """Kesik operandlar ve 32-bit taşmaya yol açabilecek switch sayımları boş liste döner."""
    assert il.decode(code) == []


def test_il_decode_zero_target_switch() -> None:
    """Sıfır hedefli switch komutu (ECMA-335 III.3.66) geçerlidir ve sonraki komutu bozmaz."""
    code = b"\x45" + struct.pack("<I", 0) + b"\x2a"
    assert il.decode(code) == [(0x45, 1), (0x2A, 6)]


def test_il_method_body_malformed_and_extended_fat_headers() -> None:
    """Geçersiz/kesik/aşırı büyük yöntem başlıkları None döner; 16 baytlık fat başlık çalışır."""
    samples: dict[int, bytes] = {
        0x100: b"",
        0x200: b"\x01\x2a",
        0x300: b"\x02",
        0x400: b"\x03\x30\x08\x00",
        0x500: struct.pack("<HHII", 0x2003, 8, 4, 0) + b"\x2a" * 4,
        0x600: struct.pack("<HHII", 0x3003, 8, il.MAX_BODY + 1, 0) + b"\x2a" * 4,
        0x700: struct.pack("<HHII", 0x3003, 8, 0xFFFFFFFF, 0) + b"\x2a" * 4,
        0x800: struct.pack("<HHII", 0x3003, 8, 0, 0),
        0x900: struct.pack("<HHIII", 0x4003, 8, 2, 0, 0) + b"\x02\x2a",
    }

    def read(rva: int, size: int) -> bytes:
        base = max(k for k in samples if k <= rva)
        return samples[base][rva - base : rva - base + size]

    for bad_rva in (0x100, 0x200, 0x300, 0x400, 0x500, 0x600, 0x700, 0x800):
        assert il.method_body(read, bad_rva) is None
    assert il.method_body(read, 0x900) == b"\x02\x2a"


@pytest.mark.parametrize(
    ("blob", "pos"),
    [
        (b"\x01", 1),
        (b"\x80", 0),
        (b"\xc0\x00\x01", 0),
        (b"\xe0\x00\x00\x00", 0),
        (b"\xff\xff\xff\xff", 0),
    ],
)
def test_il_compressed_integer_malformed_returns_none(blob: bytes, pos: int) -> None:
    """Kesik veya geçersiz önekli ECMA-335 sıkıştırılmış tamsayıları None döner."""
    assert il._compressed(blob, pos) is None


@_NEED_DNFILE
def test_il_extract_valid_minimal_and_malformed_bodies() -> None:
    """Geçerli gövdeden sabit çıkarılır; bozuk RVA, aşırı gövde ve geçersiz tokenlar atlanır."""
    valid = _build_minimal_clr_pe()
    found = il.extract(valid, "valid.dll")
    assert [(c.value, c.where) for c in found] == [("secret", "valid.dll App.Program::Check")]

    oob_rva = _build_minimal_clr_pe(method_rva_override=0x7FFFFFFF)
    assert il.extract(oob_rva, "oob_rva.dll") == []

    huge_fat = _build_minimal_clr_pe(method_body_raw=struct.pack("<HHII", 0x3003, 8, 0xFFFFFFFF, 0) + b"\x2a")
    assert il.extract(huge_fat, "huge_fat.dll") == []

    huge_switch = _build_minimal_clr_pe(il_code=b"\x45" + struct.pack("<I", 0xFFFFFFFF))
    assert il.extract(huge_switch, "huge_switch.dll") == []

    bad_tokens = _build_minimal_clr_pe(
        il_code=(
            b"\x72"
            + struct.pack("<I", 0x70FFFFFF)
            + b"\x28"
            + struct.pack("<I", 0x0A00FFFF)
            + b"\x28"
            + struct.pack("<I", 0xFF000001)
            + b"\x2a"
        )
    )
    assert il.extract(bad_tokens, "bad_tokens.dll") == []


@_NEED_DNFILE
def test_il_extract_null_rid_token_must_not_match_last_row() -> None:
    """ECMA-335 II.22 uyarınca RID 0 null tokendır; MemberRef son satırına eşleşmemeli."""
    il_code = b"\x72" + struct.pack("<I", 0x70000001) + b"\x28" + struct.pack("<I", 0x0A000000) + b"\x2a"
    data = _build_minimal_clr_pe(il_code=il_code)
    assert il.extract(data, "null_rid.dll") == []
