"""iOS statik analizi (ADR 0051): küçük Mach-O dosyaları ve IPA'lar testte üretilir."""

from __future__ import annotations

import json
import plistlib
import struct
import zipfile
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from aegis.cli.app import app
from aegis.cli.commands.static import static_platform
from aegis.core.config import StaticSection
from aegis.core.errors import ConfigError
from aegis.core.hints import StaticResult
from aegis.core.models import Platform
from aegis.static.base import StaticContext, UnsafeArchive
from aegis.static.ios import macho
from aegis.static.ios.analyzer import IosStaticAnalyzer
from aegis.static.ios.plists import ats_rules, load_plist

SAFE_IMPORTS = ("_objc_msgSend", "_objc_release", "___stack_chk_fail")
INFO: dict[str, Any] = {
    "CFBundleExecutable": "Ornek",
    "CFBundleIdentifier": "test.aegis.ornek",
    "CFBundleShortVersionString": "1.2",
    "CFBundleVersion": "7",
    "MinimumOSVersion": "15.0",
}


def build_macho(
    imports: tuple[str, ...] = SAFE_IMPORTS,
    *,
    pie: bool = True,
    cryptid: int = 0,
    platform: int = 2,
    libraries: tuple[str, ...] = (),
    entitlements: dict[str, Any] | None = None,
    text: bytes = b"",
    cpu: int = 0x0100000C,
) -> bytes:
    """Kuralların okuduğu alanları doğru dolduran en küçük 64 bit Mach-O."""
    names = b"\0"
    symbols = b""
    for name in ("_main", *imports):
        kind = 0x0F if name == "_main" else 0x01  # tanımlı dış sembol / tanımsız dış sembol
        symbols += struct.pack("<IBBHQ", len(names), kind, 0, 0, 0)
        names += name.encode() + b"\0"
    signature = b""
    if entitlements is not None:
        xml = plistlib.dumps(entitlements)
        blob = struct.pack(">2I", 0xFADE7171, 8 + len(xml)) + xml
        signature = struct.pack(">5I", 0xFADE0CC0, 20 + len(blob), 1, 5, 20) + blob

    def commands(base: int) -> list[bytes]:
        symoff = base + len(text)
        stroff = symoff + len(symbols)
        out = [
            struct.pack("<6I", 0x32, 24, platform, 15 << 16, 15 << 16, 0),
            struct.pack("<6I", 0x2C, 24, 0, 0, cryptid, 0),
            struct.pack("<6I", 0x2, 24, symoff, len(imports) + 1, stroff, len(names)),
            struct.pack("<8I", 0xB, 80, 0, 0, 0, 1, 1, len(imports)) + b"\0" * 48,
        ]
        for library in libraries:
            raw = library.encode() + b"\0"
            raw += b"\0" * (-len(raw) % 8)
            out.append(struct.pack("<6I", 0xC, 24 + len(raw), 24, 0, 0, 0) + raw)
        if signature:
            out.append(struct.pack("<4I", 0x1D, 16, stroff + len(names), len(signature)))
        return out

    size = sum(map(len, commands(0)))
    load = commands(32 + size)
    header = struct.pack("<8I", 0xFEEDFACF, cpu, 0, 2, len(load), size, 0x200000 if pie else 0, 0)
    return header + b"".join(load) + text + symbols + names + signature


def build_fat(*slices: tuple[int, bytes]) -> bytes:
    offset = 8 + 20 * len(slices)
    table, body = b"", b""
    for cpu, data in slices:
        table += struct.pack(">5I", cpu, 0, offset + len(body), len(data), 0)
        body += data
    return struct.pack(">2I", 0xCAFEBABE, len(slices)) + table + body


def make_ipa(
    path: Path, info: dict[str, Any] | None = None, binary: bytes | None = None, files: Any = None
) -> Path:
    with zipfile.ZipFile(path, "w") as archive:
        root = "Payload/Ornek.app/"
        archive.writestr(root + "Info.plist", plistlib.dumps(INFO | (info or {}), fmt=plistlib.FMT_BINARY))
        archive.writestr(root + "Ornek", build_macho() if binary is None else binary)
        for name, data in (files or {}).items():
            archive.writestr(root + name, data)
    return path


def analyze(path: Path) -> StaticResult:
    return IosStaticAnalyzer().analyze(path, StaticContext(StaticSection()))


def rules(result: StaticResult) -> set[str]:
    return {f.candidate.rule_id for f in result.findings}


# ---------------------------------------------------------------- Mach-O
def test_macho_fields() -> None:
    swift = ("/usr/lib/swift/libswiftCore.dylib",)
    data = build_macho(libraries=swift, entitlements={"get-task-allow": True})
    (item,) = macho.parse(data)
    assert (item.arch, item.platform, item.min_os) == ("arm64", "ios", "15.0")
    assert item.pie
    assert item.swift
    assert item.executable
    assert not item.encrypted
    assert item.imports == frozenset(SAFE_IMPORTS)  # tanımlı _main içe aktarma değildir
    assert load_plist(item.entitlements or b"") == {"get-task-allow": True}
    assert item.errors == []


def test_macho_universal_and_java_class() -> None:
    fat = build_fat((0x01000007, build_macho(cpu=0x01000007, pie=False)), (0x0100000C, build_macho()))
    assert [(s.arch, s.pie) for s in macho.parse(fat)] == [("x86_64", False), ("arm64", True)]
    assert macho.parse(b"\xca\xfe\xba\xbe\x00\x00\x00\x41" + b"\0" * 64) == []  # Java 21 sınıf dosyası


def test_macho_truncated_never_raises() -> None:
    data = build_macho(entitlements={"get-task-allow": True}, libraries=("/usr/lib/libobjc.A.dylib",))
    for end in range(0, len(data), 3):
        macho.parse(data[:end])
    (item,) = macho.parse(data[:60])
    assert item.errors


# ---------------------------------------------------------------- plist kuralları
def test_ats_targeted_key_disables_arbitrary_loads_on_ios_10() -> None:
    ats = {"NSAllowsArbitraryLoads": True, "NSAllowsLocalNetworking": False}
    info = {"NSAppTransportSecurity": ats}
    assert ats_rules(info, "Info.plist", (15, 0)) == []
    assert [f.candidate.rule_id for f in ats_rules(info, "Info.plist", (9, 0))] == ["STATIC-IOS-001"]


def test_ats_domains() -> None:
    domains = {
        "eski.test": {"NSExceptionAllowsInsecureHTTPLoads": True, "NSIncludesSubdomains": True},
        "tls.test": {"NSExceptionMinimumTLSVersion": "TLSv1.0"},
        "saglam.test": {"NSExceptionMinimumTLSVersion": "TLSv1.3"},
        "localhost": {"NSExceptionAllowsInsecureHTTPLoads": True},
        "bozuk.test": "metin",
    }
    found = ats_rules({"NSAppTransportSecurity": {"NSExceptionDomains": domains}}, "Info.plist", (15,))
    assert [f.location.element for f in found] == [
        "NSExceptionDomains eski.test",
        "NSExceptionDomains tls.test",
    ]


@pytest.mark.parametrize("data", [b"", b"bplist00", b"bplist00" + b"\xff" * 40, b"<?xml version='1.0'?><a>"])
def test_broken_plist_is_none(data: bytes) -> None:
    assert load_plist(data) is None


# ---------------------------------------------------------------- paket
def test_clean_app_has_no_findings(tmp_path: Path) -> None:
    binary = build_macho(entitlements={"aps-environment": "production"})
    result = analyze(make_ipa(tmp_path / "a.ipa", binary=binary))
    assert rules(result) == set()
    assert result.app.app_id == "test.aegis.ornek"
    assert (result.app.version_name, result.app.version_code) == ("1.2", "7")
    assert result.app.debuggable is False
    assert result.complete
    assert result.limitations == ()


def test_insecure_app(tmp_path: Path) -> None:
    info = {
        "NSAppTransportSecurity": {"NSAllowsArbitraryLoads": True},
        "CFBundleURLTypes": [{"CFBundleURLSchemes": ["AegisOrnek"]}],
        "NSCameraUsageDescription": " ",
        "UIFileSharingEnabled": True,
    }
    binary = build_macho(
        (
            "_objc_msgSend",
            "_strcpy",
            "_NSFileProtectionNone",
            "_kSecAttrAccessibleAlways",
            "_OBJC_CLASS_$_CNContactStore",
            "_OBJC_CLASS_$_AVCaptureDevice",
        ),
        pie=False,
        entitlements={
            "get-task-allow": True,
            "com.apple.developer.associated-domains": ["applinks:ornek.test", "webcredentials:x.test"],
        },
        text=b"\0http://api.ornek.test/v1\0AKIAQ7R2M9X4T8W6Z3LP\0",
    )
    result = analyze(make_ipa(tmp_path / "a.ipa", info, binary))
    numbers = ("01", "04", "05", "06", "07", "08", "09", "10", "11", "12", "13", "14")
    assert rules(result) == {f"STATIC-IOS-0{n}" for n in numbers} | {"STATIC-SECRET-AWS"}
    missing = {f.location.element for f in result.findings if f.candidate.rule_id == "STATIC-IOS-010"}
    assert missing == {"CNContactStore", "NSCameraUsageDescription"}  # kamera açıklaması var ama boş
    assert result.hints.deep_link_patterns == ("aegisornek://*", "https://ornek.test/*")
    assert result.hints.candidate_hosts == ("api.ornek.test",)
    assert result.app.debuggable is True
    assert "AKIAQ7R2M9X4T8W6Z3LP" not in result.model_dump_json()


def test_swift_binary_skips_canary_and_arc(tmp_path: Path) -> None:
    binary = build_macho(("_objc_msgSend",), libraries=("/usr/lib/swift/libswiftCore.dylib",))
    assert rules(analyze(make_ipa(tmp_path / "a.ipa", binary=binary))) == set()


def test_simulator_build_skips_entitlements(tmp_path: Path) -> None:
    binary = build_macho(platform=7, entitlements={"get-task-allow": True})
    result = analyze(make_ipa(tmp_path / "a.ipa", binary=binary))
    assert rules(result) == set()
    assert any("Simülatör" in line for line in result.limitations)


def test_store_encryption_is_reported(tmp_path: Path) -> None:
    binary = build_macho(cryptid=1, text=b"\0AKIAQ7R2M9X4T8W6Z3LP\0")
    result = analyze(make_ipa(tmp_path / "a.ipa", binary=binary))
    assert rules(result) == set()
    assert not result.complete
    assert any("App Store şifrelemesi" in line for line in result.limitations)


def test_profile_fallback_hides_devices(tmp_path: Path) -> None:
    profile = {
        "Entitlements": {"get-task-allow": True},
        "ProvisionedDevices": ["00008110-000A11112222333E"],
        "Name": "Gizli Ekip",
    }
    files = {"embedded.mobileprovision": b"\x30\x82\x01" + plistlib.dumps(profile) + b"\x00\xff"}
    result = analyze(make_ipa(tmp_path / "a.ipa", files=files))
    assert rules(result) == {"STATIC-IOS-005"}
    assert result.stats["profile"] == "development"
    dump = result.model_dump_json()
    assert "00008110" not in dump
    assert "Gizli Ekip" not in dump


def test_resources_extensions_and_runtime(tmp_path: Path) -> None:
    extension = {"NSAppTransportSecurity": {"NSAllowsArbitraryLoadsInWebContent": True}}
    secret = {"Sunucu": {"api_key": "q9Zt7Lm2Xv5Rk8Wp3Bn6"}}
    files = {
        "ayar.plist": plistlib.dumps(secret, fmt=plistlib.FMT_BINARY),
        "main.jsbundle": b'var u="https://js.ornek.test/x";',
        "PlugIns/Ek.appex/Info.plist": plistlib.dumps(extension),
        "PlugIns/Ek.appex/Ek": build_macho(pie=False),
        "Frameworks/libswiftCore.dylib": build_macho(("_strcpy",), pie=False),
    }
    result = analyze(make_ipa(tmp_path / "a.ipa", files=files))
    assert {(f.candidate.rule_id, f.location.file) for f in result.findings} == {
        ("STATIC-IOS-003", "PlugIns/Ek.appex/Info.plist"),
        ("STATIC-IOS-006", "PlugIns/Ek.appex/Ek"),
        ("STATIC-SECRET-GENERIC", "ayar.plist"),
    }
    assert result.stats["binaries_runtime"] == 1
    assert result.hints.ui_frameworks == ("react-native",)
    assert result.hints.candidate_hosts == ("js.ornek.test",)


def test_folder_and_ipa_give_same_findings(tmp_path: Path) -> None:
    ipa = make_ipa(tmp_path / "a.ipa", {"UIFileSharingEnabled": True}, build_macho(("_strcpy",), pie=False))
    with zipfile.ZipFile(ipa) as archive:
        archive.extractall(tmp_path)
    folder = tmp_path / "Payload" / "Ornek.app"
    assert analyze(folder).findings == analyze(ipa).findings
    assert static_platform(folder) is Platform.IOS
    assert static_platform(ipa) is Platform.IOS


def test_bad_inputs(tmp_path: Path) -> None:
    empty = tmp_path / "bos.ipa"
    with zipfile.ZipFile(empty, "w") as archive:
        archive.writestr("Payload/okubeni.txt", "x")
    with pytest.raises(ConfigError):
        analyze(empty)
    slip = tmp_path / "kacak.ipa"
    with zipfile.ZipFile(slip, "w") as archive:
        archive.writestr("Payload/A.app/../../../x", "x")
    with pytest.raises(UnsafeArchive):
        analyze(slip)
    broken = tmp_path / "bozuk.ipa"
    broken.write_bytes(b"zip degil")
    with pytest.raises(UnsafeArchive):
        analyze(broken)


def test_cli_writes_report(tmp_path: Path) -> None:
    ipa = make_ipa(tmp_path / "a.ipa", binary=build_macho(entitlements={"get-task-allow": True}))
    args = ["static", "-a", str(ipa), "--out", str(tmp_path / "r"), "-f", "json,sarif"]
    result = CliRunner().invoke(app, args)
    assert result.exit_code == 1, result.output  # get-task-allow yüksek şiddetli
    (path,) = (tmp_path / "r").glob("*/report.json")
    report = json.loads(path.read_text(encoding="utf-8"))
    assert [(f["rule_id"], f["severity"]) for f in report["findings"]] == [("STATIC-IOS-005", "high")]
