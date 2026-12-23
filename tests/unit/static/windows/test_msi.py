"""MSI tablo ayrıştırıcı, STATIC-WIN-015 ve MSZIP CAB açıcı birim testleri — ADR 0045."""

from __future__ import annotations

import struct
import zlib
from pathlib import Path

import pytest

from aegis.static.windows import msi
from aegis.static.windows.msi import analyze_msi, decode_stream_name, extract_cab

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures" / "windows" / "msi"


def _build_cab(
    entries: list[tuple[str, bytes]],
    *,
    comp_type: int = 1,
    block_size: int = 32 * 1024,
) -> bytes:
    """Testler için geçerli bir Microsoft CAB (`MSCF`) bayt akışı oluşturur (tür 0 veya MSZIP 1)."""
    folder_parts: list[bytes] = []
    file_meta: list[tuple[str, int, bytes]] = []
    offset = 0
    for name, content in entries:
        file_meta.append((name, offset, content))
        folder_parts.append(content)
        offset += len(content)
    folder_raw = b"".join(folder_parts)

    cfdata_blocks: list[bytes] = []
    history = b""
    for start in range(0, len(folder_raw), block_size):
        chunk = folder_raw[start : start + block_size]
        if comp_type == 0:
            payload = chunk
        elif comp_type == 1:
            comp = (
                zlib.compressobj(zlib.Z_DEFAULT_COMPRESSION, zlib.DEFLATED, -15, zdict=history)
                if history
                else zlib.compressobj(zlib.Z_DEFAULT_COMPRESSION, zlib.DEFLATED, -15)
            )
            payload = b"CK" + comp.compress(chunk) + comp.flush()
            history = (history + chunk)[-(32 * 1024) :]
        else:
            payload = chunk
        cfdata_blocks.append(struct.pack("<IHH", 0, len(payload), len(chunk)) + payload)

    cffiles = b"".join(
        struct.pack("<IIHHHH", len(content), uoff, 0, 0, 0, 0x0080) + name.encode("utf-8") + b"\x00"
        for name, uoff, content in file_meta
    )
    cfdata_blob = b"".join(cfdata_blocks)

    coff_files = 36 + 8
    coff_data = coff_files + len(cffiles)
    total_size = coff_data + len(cfdata_blob)

    cfheader = struct.pack(
        "<4sIIIIIBBHHHHH",
        b"MSCF",
        0,
        total_size,
        0,
        coff_files,
        0,
        3,
        1,
        1,
        len(entries),
        0,
        0,
        0,
    )
    cffolder = struct.pack("<IHH", coff_data, len(cfdata_blocks), comp_type)
    return cfheader + cffolder + cffiles + cfdata_blob


@pytest.mark.parametrize(
    ("encoded", "expected"),
    [
        ("\u4840\u3f7f\u4164\u422f\u4836", "!_Tables"),
        ("\u4840\u430f\u422f", "!File"),
        ("\u4126\u3865\u41be\u4164", "cab1.cab"),
        ("\x05SummaryInformation", "\x05SummaryInformation"),
        ("", ""),
    ],
)
def test_decode_stream_name(encoded: str, expected: str) -> None:
    assert decode_stream_name(encoded) == expected


def test_mszip_msi_tables_finding_and_files() -> None:
    raw = (FIXTURES / "aegis-test-mszip.msi").read_bytes()
    report = analyze_msi(raw, "aegis-test-mszip.msi")

    assert report.skipped == []
    assert report.product_name == "AegisMsiTest"
    assert report.product_version == "1.2.3"
    assert report.manufacturer == "AegisLocal Test"
    assert report.properties["ProductName"] == "AegisMsiTest"
    assert report.properties["ProductVersion"] == "1.2.3"
    assert report.properties["Manufacturer"] == "AegisLocal Test"

    action_names = {action for action, _, _, _ in report.custom_actions}
    assert {"ElevatedCmd", "PlainCmd"} <= action_names

    assert len(report.findings) == 1
    hit = report.findings[0]
    assert hit.candidate.rule_id == "STATIC-WIN-015"
    assert hit.location.file == "aegis-test-mszip.msi"
    assert hit.location.element == "CustomAction ElevatedCmd"
    assert "SYSTEM" in hit.candidate.description
    assert "[SystemFolder]cmd.exe /c echo aegis" in hit.candidate.description

    by_path = {item.rel_path: item.data for item in report.files}
    assert "aegis-test-mszip.msi!/config.ini" in by_path
    assert "aegis-test-mszip.msi!/readme.txt" in by_path
    assert by_path["aegis-test-mszip.msi!/config.ini"] == (FIXTURES / "config.ini").read_bytes()
    assert by_path["aegis-test-mszip.msi!/readme.txt"] == (FIXTURES / "readme.txt").read_bytes()

    assert report.strings
    assert "AegisMsiTest" in report.strings


def test_high_msi_lzx_files_and_same_tables() -> None:
    raw = (FIXTURES / "aegis-test-high.msi").read_bytes()
    report = analyze_msi(raw, "aegis-test-high.msi")

    assert report.product_name == "AegisMsiTest"
    assert report.product_version == "1.2.3"
    assert report.manufacturer == "AegisLocal Test"

    action_names = {action for action, _, _, _ in report.custom_actions}
    assert {"ElevatedCmd", "PlainCmd"} <= action_names

    assert len(report.findings) == 1
    assert report.findings[0].candidate.rule_id == "STATIC-WIN-015"
    assert report.findings[0].location.element == "CustomAction ElevatedCmd"

    assert report.skipped == []
    by_path = {f.rel_path: f.data for f in report.files}
    assert by_path == {
        f"aegis-test-high.msi!/{n}": (FIXTURES / n).read_bytes() for n in ("config.ini", "readme.txt")
    }
    late = analyze_msi(raw, "aegis-test-high.msi", deadline=0.0)
    assert late.files == []
    assert any("zaman sınırı" in note for note in late.skipped)


def test_cab_decompressor_none_and_mszip_multiblock() -> None:
    # Sıkıştırmasız (tür 0)
    plain_entries = [("alpha.txt", b"merhaba aegis"), ("beta.bin", bytes(range(64)))]
    plain_cab = _build_cab(plain_entries, comp_type=0)
    files, skipped = extract_cab(plain_cab, "pkg.msi")
    assert skipped == []
    assert [(f.rel_path, f.data) for f in files] == [
        ("pkg.msi!/alpha.txt", b"merhaba aegis"),
        ("pkg.msi!/beta.bin", bytes(range(64))),
    ]

    # MSZIP (tür 1): 32 KB geçmiş sözlüğünü zorlayan çok bloklu içerik
    big_payload = (b"AEGIS_MSZIP_SHARED_WINDOW_0123456789_" * 1400) + b"SON"
    assert len(big_payload) > 32 * 1024
    mszip_entries = [("FileKey1", big_payload), ("FileKey2", b"kisa-dosya")]
    mszip_cab = _build_cab(mszip_entries, comp_type=1)
    files2, skipped2 = extract_cab(
        mszip_cab,
        "pkg.msi",
        file_name_map={"FileKey1": "buyuk.dat", "FileKey2": "not.txt"},
    )
    assert skipped2 == []
    assert [(f.rel_path, f.data) for f in files2] == [
        ("pkg.msi!/buyuk.dat", big_payload),
        ("pkg.msi!/not.txt", b"kisa-dosya"),
    ]


def test_cab_lying_sizes_and_bad_signature() -> None:
    valid_cab = bytearray(_build_cab([("a.txt", b"A" * 512)], comp_type=1))

    # 1. CFHEADER.cbCabinet gerçek akış boyutundan büyük
    lying_cab_size = bytearray(valid_cab)
    struct.pack_into("<I", lying_cab_size, 8, len(lying_cab_size) + 1024)
    files, skipped = extract_cab(bytes(lying_cab_size), "bad.msi")
    assert files == []
    assert skipped

    # 2. CFFILE.cbFile gerçek klasör verisinden büyük
    lying_file_size = bytearray(valid_cab)
    struct.pack_into("<I", lying_file_size, 44, 50_000)
    files, skipped = extract_cab(bytes(lying_file_size), "bad.msi")
    assert files == []
    assert skipped

    # 3. CFDATA.cbUncomp sıkıştırılmış çıktının gerçek boyutundan küçük (bomba/yalan boyut)
    coff_data = struct.unpack_from("<I", valid_cab, 36)[0]
    lying_uncomp = bytearray(valid_cab)
    struct.pack_into("<H", lying_uncomp, coff_data + 6, 8)
    files, skipped = extract_cab(bytes(lying_uncomp), "bad.msi")
    assert files == []
    assert skipped

    # 4. CFDATA.cbData akış sonunu aşıyor
    lying_data_len = bytearray(valid_cab)
    struct.pack_into("<H", lying_data_len, coff_data + 4, 60_000)
    files, skipped = extract_cab(bytes(lying_data_len), "bad.msi")
    assert files == []
    assert skipped

    # 5. Bozuk MSZIP imzası ('CK' yerine 'XX')
    bad_sig = bytearray(valid_cab)
    bad_sig[coff_data + 8 : coff_data + 10] = b"XX"
    files, skipped = extract_cab(bytes(bad_sig), "bad.msi")
    assert files == []
    assert skipped

    # 6. Sıkıştırmasız CAB'da cbData != cbUncomp
    plain_cab = bytearray(_build_cab([("a.txt", b"hello world")], comp_type=0))
    plain_coff_data = struct.unpack_from("<I", plain_cab, 36)[0]
    struct.pack_into("<H", plain_cab, plain_coff_data + 6, 99)
    files, skipped = extract_cab(bytes(plain_cab), "bad.msi")
    assert files == []
    assert skipped


def test_garbage_and_truncated_msi() -> None:
    empty_report = analyze_msi(b"", "bos.msi")
    assert empty_report.skipped
    assert empty_report.files == []

    garbage_report = analyze_msi(b"bu bir msi veya ole dosyasi degildir" * 20, "cop.msi")
    assert garbage_report.skipped
    assert garbage_report.files == []

    raw = (FIXTURES / "aegis-test-mszip.msi").read_bytes()
    for cut in (512, len(raw) // 2):
        trunc_report = analyze_msi(raw[:cut], "kesik.msi")
        assert trunc_report.skipped


def test_cab_limits_via_monkeypatch(monkeypatch: pytest.MonkeyPatch) -> None:
    raw = (FIXTURES / "aegis-test-mszip.msi").read_bytes()

    monkeypatch.setattr(msi, "MAX_CAB_MEMBERS", 1)
    rep_members = analyze_msi(raw, "aegis-test-mszip.msi")
    assert rep_members.files == []
    assert rep_members.skipped

    monkeypatch.setattr(msi, "MAX_CAB_MEMBERS", 20_000)
    monkeypatch.setattr(msi, "MAX_CAB_TOTAL_BYTES", 10)
    rep_bytes = analyze_msi(raw, "aegis-test-mszip.msi")
    assert rep_bytes.files == []
    assert rep_bytes.skipped


def test_custom_action_target_truncation_and_non_elevated_ignored() -> None:
    long_target = "X" * 250
    hit = msi._evaluate_custom_action("app.msi", "RunSys", 34 | 0x400 | 0x800, "DIR", long_target)
    assert hit is not None
    assert hit.candidate.rule_id == "STATIC-WIN-015"
    assert hit.location.element == "CustomAction RunSys"
    assert "X" * 200 in hit.candidate.description
    assert "X" * 201 not in hit.candidate.description

    # NoImpersonate eksik, InScript eksik veya çalıştırılabilir olmayan tür (51 = SetProperty)
    assert msi._evaluate_custom_action("app.msi", "A", 34 | 0x400, "DIR", "cmd") is None
    assert msi._evaluate_custom_action("app.msi", "B", 34 | 0x800, "DIR", "cmd") is None
    assert msi._evaluate_custom_action("app.msi", "C", 51 | 0x400 | 0x800, "PROP", "val") is None
