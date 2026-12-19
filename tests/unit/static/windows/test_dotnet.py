""".NET (CLR) derleme ve tek dosya paketi birim testleri — ADR 0045."""

from __future__ import annotations

import struct
import zlib
from pathlib import Path

import pytest

from aegis.static.windows.dotnet import (
    BUNDLE_SIGNATURE,
    analyze_dotnet,
    decode_debuggable_blob,
)

ROOT = Path(__file__).resolve().parents[4]
PE_FIXTURES = ROOT / "tests" / "fixtures" / "windows" / "pe"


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


def _raw_deflate(payload: bytes) -> bytes:
    comp = zlib.compressobj(wbits=-15)
    return comp.compress(payload) + comp.flush()


def _build_bundle(
    entries: list[tuple[str, bytes, bool]],
    *,
    major: int = 6,
    minor: int = 0,
    bundle_id: str = "test-bundle",
    prefix: bytes = b"APPHOST_STUB_DATA",
) -> bytes:
    buf = bytearray(prefix)
    meta: list[tuple[int, int, int, str]] = []
    for path, payload, compress in entries:
        offset = len(buf)
        if compress and major >= 6:
            compressed = _raw_deflate(payload)
            meta.append((offset, len(payload), len(compressed), path))
            buf.extend(compressed)
        else:
            meta.append((offset, len(payload), 0, path))
            buf.extend(payload)

    header_offset = len(buf)
    buf.extend(struct.pack("<IIi", major, minor, len(meta)))
    buf.extend(_encode_lp_str(bundle_id))
    if major >= 2:
        buf.extend(struct.pack("<qqqqQ", 0, 0, 0, 0, 0))
    for offset, orig_size, comp_size, path in meta:
        if major >= 6:
            buf.extend(struct.pack("<qqqB", offset, orig_size, comp_size, 1))
        else:
            buf.extend(struct.pack("<qqB", offset, orig_size, 1))
        buf.extend(_encode_lp_str(path))

    buf.extend(struct.pack("<q", header_offset))
    buf.extend(BUNDLE_SIGNATURE)
    return bytes(buf)


# ---------------------------------------------------------------- gerçek PE / .NET örnekleri
def test_dotnet_buggy_dll_reports_008_and_user_strings() -> None:
    data = (PE_FIXTURES / "dotnet" / "AegisTargetWin-buggy.dll").read_bytes()
    report = analyze_dotnet(data, "AegisTargetWin-buggy.dll")

    assert report.assembly_name == "AegisTargetWin"
    assert [f.candidate.rule_id for f in report.findings] == ["STATIC-WIN-008"]
    assert report.findings[0].location.file == "AegisTargetWin-buggy.dll"
    assert report.findings[0].location.element == "DebuggableAttribute"
    assert "AKIA4AEGISX7Q2LMN8RT" in report.user_strings
    assert report.skipped == []


def test_dotnet_fixed_dll_has_no_008() -> None:
    data = (PE_FIXTURES / "dotnet" / "AegisTargetWin-fixed.dll").read_bytes()
    report = analyze_dotnet(data, "AegisTargetWin-fixed.dll")

    assert report.assembly_name == "AegisTargetWin"
    assert report.findings == []
    assert report.skipped == []


def test_dotnet_system_numerics_has_no_008() -> None:
    data = (PE_FIXTURES / "dotnet" / "System.Numerics.dll").read_bytes()
    report = analyze_dotnet(data, "System.Numerics.dll")

    assert report.assembly_name == "System.Numerics"
    assert report.findings == []
    assert report.skipped == []


def test_dotnet_apphost_zero_bundle_offset_is_empty() -> None:
    data = (PE_FIXTURES / "dotnet" / "AegisTargetWin.exe").read_bytes()
    assert BUNDLE_SIGNATURE in data
    report = analyze_dotnet(data, "AegisTargetWin.exe")

    assert report.assembly_name is None
    assert report.findings == []
    assert report.user_strings == []
    assert report.bundle_entries == []
    assert report.skipped == []


def test_native_pe_produces_empty_report() -> None:
    data = (PE_FIXTURES / "native" / "x64-secure.exe").read_bytes()
    report = analyze_dotnet(data, "x64-secure.exe")

    assert report.assembly_name is None
    assert report.findings == []
    assert report.user_strings == []
    assert report.bundle_entries == []
    assert report.skipped == []


def test_corrupt_bytes_skipped_without_raising() -> None:
    report = analyze_dotnet(b"not a PE file at all", "broken.dll")

    assert report.assembly_name is None
    assert report.findings == []
    assert report.bundle_entries == []
    assert report.skipped


# ---------------------------------------------------------------- DebuggableAttribute çözümü
@pytest.mark.parametrize(
    ("blob", "expected"),
    [
        # DebuggingModes (int32): prolog 0x0001 + modes + NumNamed=0
        (struct.pack("<HIH", 0x0001, 0x107, 0), True),
        (struct.pack("<HIH", 0x0001, 0x100, 0), True),
        (struct.pack("<HIH", 0x0001, 0x002, 0), False),
        (struct.pack("<HIH", 0x0001, 0x000, 0), False),
        # İki bool kurucusu: (isJITTrackingEnabled, isJITOptimizerDisabled) + NumNamed=0
        (struct.pack("<HBBH", 0x0001, 1, 1, 0), True),
        (struct.pack("<HBBH", 0x0001, 0, 1, 0), True),
        (struct.pack("<HBBH", 0x0001, 1, 0, 0), False),
        (struct.pack("<HBBH", 0x0001, 0, 0, 0), False),
        # NumNamed olmadan iki bool
        (struct.pack("<HBB", 0x0001, 0, 1), True),
        (struct.pack("<HBB", 0x0001, 1, 0), False),
        # Bozuk prolog veya eksik veri
        (struct.pack("<HIH", 0x0002, 0x107, 0), False),
        (b"\x01\x00", False),
        (b"", False),
    ],
)
def test_decode_debuggable_blob(blob: bytes, expected: bool) -> None:
    assert decode_debuggable_blob(blob) is expected


# ---------------------------------------------------------------- tek dosya paketi (bundle)
def test_bundle_v6_stored_and_deflate_entries() -> None:
    stored = b"plain-assembly-bytes"
    compressed = b"compressed-payload-" * 50
    bundle = _build_bundle(
        [
            ("app.dll", stored, False),
            ("lib/helper.dll", compressed, True),
        ],
        major=6,
    )
    report = analyze_dotnet(bundle, "single.exe")

    assert report.skipped == []
    assert [(e.rel_path, e.data) for e in report.bundle_entries] == [
        ("single.exe!/app.dll", stored),
        ("single.exe!/lib/helper.dll", compressed),
    ]


def test_bundle_v2_stored_entries() -> None:
    first = b"v2-first-entry"
    second = b"v2-second-entry"
    bundle = _build_bundle(
        [
            ("a.dll", first, False),
            ("b.json", second, False),
        ],
        major=2,
    )
    report = analyze_dotnet(bundle, "old.exe")

    assert report.skipped == []
    assert [(e.rel_path, e.data) for e in report.bundle_entries] == [
        ("old.exe!/a.dll", first),
        ("old.exe!/b.json", second),
    ]


def test_apphost_pe_with_embedded_bundle_extracts_entries() -> None:
    """CLR başlığı olmayan gerçek apphost PE'sine gömülü paket eklenince yalnızca paket açılır."""
    apphost = bytearray((PE_FIXTURES / "dotnet" / "AegisTargetWin.exe").read_bytes())
    sig_pos = apphost.find(BUNDLE_SIGNATURE)
    assert sig_pos >= 8

    payload = b"embedded-config-bytes"
    entry_offset = len(apphost)
    apphost.extend(payload)
    header_offset = len(apphost)
    apphost.extend(struct.pack("<IIi", 6, 0, 1))
    apphost.extend(_encode_lp_str("apphost-bundle"))
    apphost.extend(struct.pack("<qqqqQ", 0, 0, 0, 0, 0))
    apphost.extend(struct.pack("<qqqB", entry_offset, len(payload), 0, 1))
    apphost.extend(_encode_lp_str("appsettings.json"))
    apphost[sig_pos - 8 : sig_pos] = struct.pack("<q", header_offset)

    report = analyze_dotnet(bytes(apphost), "bundled.exe")

    assert report.assembly_name is None
    assert report.findings == []
    assert report.skipped == []
    assert [(e.rel_path, e.data) for e in report.bundle_entries] == [
        ("bundled.exe!/appsettings.json", payload),
    ]


def test_bundle_malicious_headers_and_entries_skipped() -> None:
    # 1) Dosya dışına taşan başlık konumu
    bad_offset = struct.pack("<q", 999_999) + BUNDLE_SIGNATURE
    r1 = analyze_dotnet(bad_offset, "oob.exe")
    assert r1.bundle_entries == []
    assert r1.skipped

    # 2) Negatif başlık konumu
    neg_offset = struct.pack("<q", -42) + BUNDLE_SIGNATURE
    r2 = analyze_dotnet(neg_offset, "neg.exe")
    assert r2.bundle_entries == []
    assert r2.skipped

    # 3) Aşırı büyük dosya sayısı
    buf = bytearray(b"PREFIX")
    hdr_off = len(buf)
    buf.extend(struct.pack("<IIi", 6, 0, 1_000_000))
    buf.extend(_encode_lp_str("huge"))
    buf.extend(struct.pack("<qqqqQ", 0, 0, 0, 0, 0))
    buf.extend(struct.pack("<q", hdr_off))
    buf.extend(BUNDLE_SIGNATURE)
    r3 = analyze_dotnet(bytes(buf), "huge.exe")
    assert r3.bundle_entries == []
    assert r3.skipped

    # 4) Dosya sınırını aşan girdi konumu/boyutu ve bozuk DEFLATE akışı
    buf4 = bytearray(b"PREFIX")
    bad_deflate_off = len(buf4)
    buf4.extend(b"\xff\xff\xff\xff")
    hdr_off4 = len(buf4)
    buf4.extend(struct.pack("<IIi", 6, 0, 2))
    buf4.extend(_encode_lp_str("bad-entries"))
    buf4.extend(struct.pack("<qqqqQ", 0, 0, 0, 0, 0))
    buf4.extend(struct.pack("<qqqB", 10_000, 50, 0, 1))
    buf4.extend(_encode_lp_str("oob.dll"))
    buf4.extend(struct.pack("<qqqB", bad_deflate_off, 100, 4, 1))
    buf4.extend(_encode_lp_str("corrupt.dll"))
    buf4.extend(struct.pack("<q", hdr_off4))
    buf4.extend(BUNDLE_SIGNATURE)
    r4 = analyze_dotnet(bytes(buf4), "corrupt.exe")
    assert r4.bundle_entries == []
    assert len(r4.skipped) == 2

    # 5) Beyan edilen boyuttan büyük açılan DEFLATE bombası
    bomb_payload = b"A" * 1024
    bomb_compressed = _raw_deflate(bomb_payload)
    buf5 = bytearray(b"PREFIX")
    bomb_off = len(buf5)
    buf5.extend(bomb_compressed)
    hdr_off5 = len(buf5)
    buf5.extend(struct.pack("<IIi", 6, 0, 1))
    buf5.extend(_encode_lp_str("bomb"))
    buf5.extend(struct.pack("<qqqqQ", 0, 0, 0, 0, 0))
    buf5.extend(struct.pack("<qqqB", bomb_off, 16, len(bomb_compressed), 1))
    buf5.extend(_encode_lp_str("bomb.dll"))
    buf5.extend(struct.pack("<q", hdr_off5))
    buf5.extend(BUNDLE_SIGNATURE)
    r5 = analyze_dotnet(bytes(buf5), "bomb.exe")
    assert r5.bundle_entries == []
    assert r5.skipped
