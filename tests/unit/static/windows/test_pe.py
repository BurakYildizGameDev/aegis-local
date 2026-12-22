"""Windows PE statik analiz birim testleri — ADR 0045 §3, §4, §7.

Gerçek derleme örnekleri yalnızca bayt olarak okunur, asla çalıştırılmaz.
"""

from __future__ import annotations

import datetime as dt
import struct
from pathlib import Path
from typing import Any

import pefile
import pytest
from asn1crypto import cms, core, keys, x509

from aegis.static.windows import pe as pe_mod
from aegis.static.windows.pe import (
    _BUNDLE_SIGNATURE,
    _dangerous,
    _requires_admin,
    _signature_expired,
    analyze_pe,
)

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures" / "windows" / "pe"
TODAY = dt.date(2026, 12, 19)


def _rule_ids(findings: list[Any]) -> set[str]:
    return {f.candidate.rule_id for f in findings}


def _make_cert(common_name: str, serial: int, not_after: dt.datetime) -> x509.Certificate:
    name = x509.Name.build({"common_name": common_name})
    rsa_key = keys.RSAPublicKey({"modulus": 65537, "public_exponent": 65537})
    tbs = x509.TbsCertificate(
        {
            "version": "v3",
            "serial_number": serial,
            "signature": {"algorithm": "sha256_rsa"},
            "issuer": name,
            "validity": {
                "not_before": x509.Time(name="utc_time", value=dt.datetime(2020, 1, 1, tzinfo=dt.UTC)),
                "not_after": x509.Time(name="utc_time", value=not_after),
            },
            "subject": name,
            "subject_public_key_info": keys.PublicKeyInfo.wrap(rsa_key, "rsa"),
        }
    )
    return x509.Certificate(
        {
            "tbs_certificate": tbs,
            "signature_algorithm": {"algorithm": "sha256_rsa"},
            "signature_value": b"\x00" * 32,
        }
    )


def _make_signer_info(
    issuer: x509.Name,
    serial: int,
    unsigned_attrs: list[dict[str, Any]] | None = None,
) -> cms.SignerInfo:
    payload: dict[str, Any] = {
        "version": "v1",
        "sid": cms.SignerIdentifier(
            name="issuer_and_serial_number",
            value=cms.IssuerAndSerialNumber({"issuer": issuer, "serial_number": serial}),
        ),
        "digest_algorithm": {"algorithm": "sha256"},
        "signature_algorithm": {"algorithm": "sha256_rsa"},
        "signature": b"\x00" * 32,
    }
    if unsigned_attrs is not None:
        payload["unsigned_attrs"] = unsigned_attrs
    return cms.SignerInfo(payload)


def _build_pkcs7(
    not_after: dt.datetime,
    *,
    timestamp_oid: str | None = None,
    extra_certs: list[x509.Certificate] | None = None,
    serial: int = 100,
) -> bytes:
    signer_cert = _make_cert("Aegis Test Signer", serial, not_after)
    issuer = signer_cert.issuer
    unsigned_attrs: list[dict[str, Any]] | None = None
    if timestamp_oid == "1.2.840.113549.1.9.6":
        counter_si = _make_signer_info(issuer, serial)
        unsigned_attrs = [{"type": "counter_signature", "values": [counter_si]}]
    elif timestamp_oid is not None:
        ts_info = cms.ContentInfo({"content_type": "data", "content": core.OctetString(b"")})
        unsigned_attrs = [{"type": timestamp_oid, "values": [ts_info]}]
    signer_info = _make_signer_info(issuer, serial, unsigned_attrs=unsigned_attrs)
    certs = [*(extra_certs or []), signer_cert]
    signed_data = cms.SignedData(
        {
            "version": "v1",
            "digest_algorithms": [{"algorithm": "sha256"}],
            "encap_content_info": {"content_type": "data"},
            "certificates": [cms.CertificateChoices(name="certificate", value=c) for c in certs],
            "signer_infos": [signer_info],
        }
    )
    return bytes(cms.ContentInfo({"content_type": "signed_data", "content": signed_data}).dump())


def _attach_pkcs7(raw_pe: bytes, pkcs7_blob: bytes) -> bytes:
    """PE kopyasının sonuna WIN_CERTIFICATE (PKCS#7) tablosu ekler ve SECURITY dizinini günceller."""
    base_pad = (-len(raw_pe)) % 8
    base = raw_pe + b"\x00" * base_pad
    dw_len = 8 + len(pkcs7_blob)
    cert_pad = (-dw_len) % 8
    win_cert = struct.pack("<IHH", dw_len + cert_pad, 0x0200, 2) + pkcs7_blob + b"\x00" * cert_pad

    pe = pefile.PE(data=base, fast_load=True)
    try:
        sec_idx = pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_SECURITY"]
        sec_dir = pe.OPTIONAL_HEADER.DATA_DIRECTORY[sec_idx]
        sec_dir.VirtualAddress = len(base)
        sec_dir.Size = len(win_cert)
        patched = bytes(pe.write())
    finally:
        pe.close()
    return patched + win_cert


# ---------------------------------------------------------------- gerçek PE örnekleri
@pytest.mark.parametrize(
    ("name", "expected_machine", "expected_rules"),
    [
        (
            "x64-insecure.exe",
            "x64",
            {"STATIC-WIN-001", "STATIC-WIN-003", "STATIC-WIN-004", "STATIC-WIN-006"},
        ),
        (
            "x86-insecure.exe",
            "x86",
            {"STATIC-WIN-001", "STATIC-WIN-003", "STATIC-WIN-004", "STATIC-WIN-006"},
        ),
        (
            "arm64-insecure.exe",
            "arm64",
            {"STATIC-WIN-004", "STATIC-WIN-006"},
        ),
    ],
)
def test_native_insecure_fixtures(
    name: str,
    expected_machine: str,
    expected_rules: set[str],
) -> None:
    data = (FIXTURES / "native" / name).read_bytes()
    report = analyze_pe(data, f"native/{name}", today=TODAY)
    assert report.machine == expected_machine
    assert report.is_dll is False
    assert report.is_dotnet is False
    assert report.signed is False
    assert report.skipped == []
    assert _rule_ids(report.findings) == expected_rules


@pytest.mark.parametrize(
    ("name", "expected_machine"),
    [
        ("x64-secure.exe", "x64"),
        ("x86-secure.exe", "x86"),
        ("arm64-secure.exe", "arm64"),
    ],
)
def test_native_secure_fixtures(name: str, expected_machine: str) -> None:
    data = (FIXTURES / "native" / name).read_bytes()
    report = analyze_pe(data, f"native/{name}", today=TODAY)
    assert report.machine == expected_machine
    assert report.skipped == []
    # x86-secure SafeSEH tablosuna sahip olduğundan STATIC-WIN-005 üretmez; yalnızca 006 beklenir.
    assert _rule_ids(report.findings) == {"STATIC-WIN-006"}


@pytest.mark.parametrize("name", ["AegisTargetWin-buggy.dll", "AegisTargetWin-fixed.dll"])
def test_dotnet_dll_fixtures(name: str) -> None:
    data = (FIXTURES / "dotnet" / name).read_bytes()
    report = analyze_pe(data, f"dotnet/{name}", today=TODAY)
    # WinExe .NET giriş derlemesi .dll uzantılı olsa da PE başlığında IMAGE_FILE_DLL biti taşımaz.
    assert report.is_dotnet is True
    assert report.il_only is True
    assert report.is_apphost is False
    assert report.skipped == []
    rules = _rule_ids(report.findings)
    assert "STATIC-WIN-004" not in rules
    assert "STATIC-WIN-005" not in rules
    assert "STATIC-WIN-009" not in rules


def test_dotnet_buggy_strings_contain_aws_key() -> None:
    data = (FIXTURES / "dotnet" / "AegisTargetWin-buggy.dll").read_bytes()
    report = analyze_pe(data, "dotnet/AegisTargetWin-buggy.dll", today=TODAY)
    assert any("AKIA4AEGISX7Q2LMN8RT" in s for s in report.strings)


def test_dotnet_apphost_and_runtime_company() -> None:
    apphost_data = (FIXTURES / "dotnet" / "AegisTargetWin.exe").read_bytes()
    apphost = analyze_pe(apphost_data, "dotnet/AegisTargetWin.exe", today=TODAY)
    assert apphost.is_dll is False
    assert apphost.is_dotnet is False
    assert apphost.is_apphost is True
    assert apphost.has_bundle is False

    runtime_data = (FIXTURES / "dotnet" / "System.Numerics.dll").read_bytes()
    runtime = analyze_pe(runtime_data, "dotnet/System.Numerics.dll", today=TODAY)
    assert runtime.is_dll is True
    assert runtime.company == "Microsoft Corporation"


# ---------------------------------------------------------------- bellekte yamalanmış sentetik durumlar
def test_patched_high_entropy_va_missing_fires_002() -> None:
    raw = (FIXTURES / "native" / "x64-secure.exe").read_bytes()
    pe = pefile.PE(data=raw, fast_load=True)
    try:
        pe.OPTIONAL_HEADER.DllCharacteristics &= ~0x0020
        patched = bytes(pe.write())
    finally:
        pe.close()

    report = analyze_pe(patched, "x64-no-heva.exe", today=TODAY)
    assert _rule_ids(report.findings) == {"STATIC-WIN-002", "STATIC-WIN-006"}
    f002 = next(f for f in report.findings if f.candidate.rule_id == "STATIC-WIN-002")
    assert f002.location.element == "DllCharacteristics.HIGH_ENTROPY_VA"
    assert "/HIGHENTROPYVA" in f002.candidate.description


def test_patched_relocs_stripped_fires_001() -> None:
    raw = (FIXTURES / "native" / "x64-secure.exe").read_bytes()
    pe = pefile.PE(data=raw, fast_load=True)
    try:
        pe.FILE_HEADER.Characteristics |= 0x0001
        patched = bytes(pe.write())
    finally:
        pe.close()

    report = analyze_pe(patched, "x64-fixed.exe", today=TODAY)
    assert _rule_ids(report.findings) == {"STATIC-WIN-001", "STATIC-WIN-006"}
    f001 = next(f for f in report.findings if f.candidate.rule_id == "STATIC-WIN-001")
    assert f001.location.element == "FILE_HEADER.RELOCS_STRIPPED"


def test_patched_load_config_guard_flags_and_safeseh() -> None:
    # CFG bayrağı varken CF_INSTRUMENTED (0x100) kaldırılırsa 004 tetiklenir.
    raw_x64 = (FIXTURES / "native" / "x64-secure.exe").read_bytes()
    pe64 = pefile.PE(data=raw_x64, fast_load=True)
    try:
        pe64.parse_data_directories(directories=[pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_LOAD_CONFIG"]])
        pe64.DIRECTORY_ENTRY_LOAD_CONFIG.struct.GuardFlags &= ~0x0100
        patched64 = bytes(pe64.write())
    finally:
        pe64.close()
    rep64 = analyze_pe(patched64, "x64-no-cf-instr.exe", today=TODAY)
    assert _rule_ids(rep64.findings) == {"STATIC-WIN-004", "STATIC-WIN-006"}
    f004 = next(f for f in rep64.findings if f.candidate.rule_id == "STATIC-WIN-004")
    assert f004.location.element == "LoadConfig.GuardFlags"

    # x86'da NO_SEH yok ve SEHandlerCount == 0 ise 005 tetiklenir.
    raw_x86 = (FIXTURES / "native" / "x86-secure.exe").read_bytes()
    pe32 = pefile.PE(data=raw_x86, fast_load=True)
    try:
        pe32.parse_data_directories(directories=[pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_LOAD_CONFIG"]])
        pe32.OPTIONAL_HEADER.DllCharacteristics &= ~0x0400
        pe32.DIRECTORY_ENTRY_LOAD_CONFIG.struct.SEHandlerCount = 0
        patched32 = bytes(pe32.write())
    finally:
        pe32.close()
    rep32 = analyze_pe(patched32, "x86-no-safeseh.exe", today=TODAY)
    assert _rule_ids(rep32.findings) == {"STATIC-WIN-005", "STATIC-WIN-006"}
    f005 = next(f for f in rep32.findings if f.candidate.rule_id == "STATIC-WIN-005")
    assert "/SAFESEH" in f005.candidate.description


def test_single_file_bundle_signature_detection() -> None:
    raw = (FIXTURES / "native" / "x64-secure.exe").read_bytes()
    with_bundle = raw + struct.pack("<q", 128) + _BUNDLE_SIGNATURE
    with_zero = raw + struct.pack("<q", 0) + _BUNDLE_SIGNATURE
    assert analyze_pe(with_bundle, "bundle.exe", today=TODAY).has_bundle is True
    assert analyze_pe(with_zero, "not-bundle.exe", today=TODAY).has_bundle is False


# ---------------------------------------------------------------- 009 ve 010 yardımcıları
def test_dangerous_imports_helper() -> None:
    found = _dangerous(["strcpy", "printf", "lstrcpyW", "strcpy", "StrCpyA", "sprintf_s", "gets"])
    assert found == ["StrCpyA", "gets", "lstrcpyW", "strcpy"]
    assert _dangerous(["CreateFileW", "memcpy_s", "snprintf"]) == []


@pytest.mark.parametrize(
    ("manifest", "expected"),
    [
        ('<requestedExecutionLevel level="requireAdministrator" uiAccess="false" />', True),
        ("<asmv3:requestedExecutionLevel uiAccess='false' level='RequireAdministrator'/>", True),
        ('<requestedExecutionLevel\n  level = "requireAdministrator"\n/>', True),
        ('<requestedExecutionLevel level="asInvoker" uiAccess="false" />', False),
        ('<requestedExecutionLevel level="highestAvailable" />', False),
        ('<!-- <requestedExecutionLevel level="requireAdministrator" /> -->', False),
        ('<other level="requireAdministrator" /><requestedExecutionLevel level="asInvoker" />', False),
    ],
)
def test_requires_admin_helper(manifest: str, expected: bool) -> None:
    assert _requires_admin(manifest) is expected


# ---------------------------------------------------------------- 016 imza süresi
def test_signature_expired_helper() -> None:
    past = dt.datetime(2025, 6, 1, tzinfo=dt.UTC)
    future = dt.datetime(2028, 6, 1, tzinfo=dt.UTC)

    expired_blob = _build_pkcs7(past)
    valid_blob = _build_pkcs7(future)
    counter_blob = _build_pkcs7(past, timestamp_oid="1.2.840.113549.1.9.6")
    rfc3161_blob = _build_pkcs7(past, timestamp_oid="1.3.6.1.4.1.311.3.3.1")
    # İlk sertifika geçerli CA, imzalayan (sid eşleşen) ikinci sertifika süresi dolmuş.
    ca_cert = _make_cert("Aegis Root CA", 1, future)
    matched_blob = _build_pkcs7(past, extra_certs=[ca_cert], serial=42)

    assert _signature_expired(expired_blob, TODAY) is True
    assert _signature_expired(valid_blob, TODAY) is False
    assert _signature_expired(counter_blob, TODAY) is False
    assert _signature_expired(rfc3161_blob, TODAY) is False
    assert _signature_expired(matched_blob, TODAY) is True
    assert _signature_expired(b"not-valid-asn1", TODAY) is None


def test_signed_pe_expiry_and_corrupt_signature() -> None:
    raw = (FIXTURES / "native" / "x64-secure.exe").read_bytes()
    past = dt.datetime(2025, 1, 1, tzinfo=dt.UTC)

    expired_pe = _attach_pkcs7(raw, _build_pkcs7(past))
    rep_exp = analyze_pe(expired_pe, "expired.exe", today=TODAY)
    assert rep_exp.signed is True
    assert rep_exp.skipped == []
    assert _rule_ids(rep_exp.findings) == {"STATIC-WIN-016"}

    ts_pe = _attach_pkcs7(raw, _build_pkcs7(past, timestamp_oid="1.2.840.113549.1.9.6"))
    rep_ts = analyze_pe(ts_pe, "timestamped.exe", today=TODAY)
    assert rep_ts.signed is True
    assert rep_ts.skipped == []
    assert rep_ts.findings == []

    bad_pe = _attach_pkcs7(raw, b"corrupt-pkcs7-bytes")
    rep_bad = analyze_pe(bad_pe, "corrupt-sig.exe", today=TODAY)
    assert rep_bad.signed is True
    assert rep_bad.findings == []
    assert len(rep_bad.skipped) == 1
    assert "corrupt-sig.exe" in rep_bad.skipped[0]


# ---------------------------------------------------------------- sınırlar, hata ve hardening=False
def test_truncated_and_garbage_bytes_skipped_without_raising() -> None:
    raw = (FIXTURES / "native" / "x64-secure.exe").read_bytes()
    for label, payload in [
        ("empty.exe", b""),
        ("garbage.exe", b"bu bir PE dosyasi degildir" * 10),
        ("trunc64.exe", raw[:64]),
        ("trunc256.exe", raw[:256]),
    ]:
        report = analyze_pe(payload, label, today=TODAY)
        assert report.findings == []
        assert len(report.skipped) == 1
        assert label in report.skipped[0]


def test_max_pe_bytes_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    raw = (FIXTURES / "native" / "x64-secure.exe").read_bytes()
    monkeypatch.setattr(pe_mod, "MAX_PE_BYTES", 64)
    report = analyze_pe(raw, "oversized.exe", today=TODAY)
    assert report.findings == []
    assert len(report.skipped) == 1
    assert "oversized.exe" in report.skipped[0]


def test_hardening_false_keeps_only_006_and_016() -> None:
    raw_insecure = (FIXTURES / "native" / "x64-insecure.exe").read_bytes()
    rep_unsigned = analyze_pe(raw_insecure, "apphost-like.exe", today=TODAY, hardening=False)
    assert _rule_ids(rep_unsigned.findings) == {"STATIC-WIN-006"}

    expired_insecure = _attach_pkcs7(
        raw_insecure,
        _build_pkcs7(dt.datetime(2025, 1, 1, tzinfo=dt.UTC)),
    )
    rep_expired = analyze_pe(expired_insecure, "signed-expired.exe", today=TODAY, hardening=False)
    assert _rule_ids(rep_expired.findings) == {"STATIC-WIN-016"}


def test_strings_false_skips_string_extraction() -> None:
    """(W9b) Çözümleyici dizgeleri çalışma zamanı denetiminden sonra kendisi çıkarır."""
    data = (FIXTURES / "dotnet" / "AegisTargetWin-buggy.dll").read_bytes()
    report = analyze_pe(data, "AegisTargetWin-buggy.dll", today=TODAY, strings=False)
    assert report.strings == []
    assert report.is_dotnet
