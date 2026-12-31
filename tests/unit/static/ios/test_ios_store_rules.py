"""iOS App Store kuralları: gizlilik bildirimi (015), SDK (016) ve en düşük sürüm (017)."""

from __future__ import annotations

import plistlib
import zipfile
from pathlib import Path
from typing import Any

import pytest

from aegis.core.config import StaticSection
from aegis.core.findings import Confidence
from aegis.static.base import StaticContext
from aegis.static.ios.analyzer import IosStaticAnalyzer

from .test_ios_static import SAFE_IMPORTS, analyze, build_macho, make_ipa, rules


def _privacy_manifest(*entries: tuple[str, list[str]]) -> bytes:
    """PrivacyInfo.xcprivacy plist içeriği üretir."""
    return plistlib.dumps(
        {
            "NSPrivacyAccessedAPITypes": [
                {
                    "NSPrivacyAccessedAPIType": api_type,
                    "NSPrivacyAccessedAPITypeReasons": reasons,
                }
                for api_type, reasons in entries
            ]
        }
    )


def _ipa_with_raw_info(path: Path, info: dict[str, Any], binary: bytes | None = None) -> Path:
    """Varsayılan INFO alanlarını karıştırmadan yalnız verilen Info.plist ile IPA üretir."""
    with zipfile.ZipFile(path, "w") as archive:
        root = "Payload/Ornek.app/"
        archive.writestr(root + "Info.plist", plistlib.dumps(info, fmt=plistlib.FMT_BINARY))
        archive.writestr(root + "Ornek", build_macho() if binary is None else binary)
    return path


# ---------------------------------------------------------------- STATIC-IOS-015
@pytest.mark.parametrize(
    ("category", "symbol"),
    [
        ("NSPrivacyAccessedAPICategoryFileTimestamp", "_stat"),
        ("NSPrivacyAccessedAPICategorySystemBootTime", "_mach_absolute_time"),
        ("NSPrivacyAccessedAPICategoryDiskSpace", "_statfs"),
        ("NSPrivacyAccessedAPICategoryUserDefaults", "_OBJC_CLASS_$_NSUserDefaults"),
    ],
)
def test_missing_privacy_manifest_for_each_category(tmp_path: Path, category: str, symbol: str) -> None:
    binary = build_macho((*SAFE_IMPORTS, symbol))
    result = analyze(make_ipa(tmp_path / "a.ipa", binary=binary))
    assert rules(result) == {"STATIC-IOS-015"}
    (found,) = result.findings
    assert found.candidate.confidence is Confidence.LIKELY
    assert category.removeprefix("NSPrivacyAccessedAPICategory") in found.candidate.description
    assert symbol in found.candidate.description
    assert "ITMS-91053" in found.candidate.description
    assert symbol not in found.candidate.fingerprint_key


def test_declared_privacy_manifest_has_no_finding(tmp_path: Path) -> None:
    binary = build_macho(
        (
            *SAFE_IMPORTS,
            "_lstat",
            "_mach_absolute_time",
            "_NSURLVolumeAvailableCapacityKey",
            "_OBJC_CLASS_$_NSUserDefaults",
        )
    )
    manifest = _privacy_manifest(
        ("NSPrivacyAccessedAPICategoryFileTimestamp", ["C617.1"]),
        ("NSPrivacyAccessedAPICategorySystemBootTime", ["35F9.1"]),
        ("NSPrivacyAccessedAPICategoryDiskSpace", ["E174.1"]),
        ("NSPrivacyAccessedAPICategoryUserDefaults", ["CA92.1"]),
    )
    result = analyze(make_ipa(tmp_path / "a.ipa", binary=binary, files={"PrivacyInfo.xcprivacy": manifest}))
    assert rules(result) == set()


def test_empty_reasons_list_reports_finding(tmp_path: Path) -> None:
    binary = build_macho((*SAFE_IMPORTS, "_OBJC_CLASS_$_NSUserDefaults"))
    manifest = _privacy_manifest(("NSPrivacyAccessedAPICategoryUserDefaults", []))
    result = analyze(make_ipa(tmp_path / "a.ipa", binary=binary, files={"PrivacyInfo.xcprivacy": manifest}))
    assert rules(result) == {"STATIC-IOS-015"}
    (found,) = result.findings
    assert "UserDefaults" in found.candidate.description
    assert "_OBJC_CLASS_$_NSUserDefaults" in found.candidate.description


def test_framework_and_app_manifests_do_not_cover_each_other(tmp_path: Path) -> None:
    file_ts = _privacy_manifest(("NSPrivacyAccessedAPICategoryFileTimestamp", ["C617.1"]))
    # Çerçevenin kendi bildirimi yokken uygulamanınki çerçeve için sayılmaz.
    fw_missing = make_ipa(
        tmp_path / "fw.ipa",
        files={
            "PrivacyInfo.xcprivacy": file_ts,
            "Frameworks/OrnekKit.framework/OrnekKit": build_macho((*SAFE_IMPORTS, "_stat")),
        },
    )
    fw_result = analyze(fw_missing)
    assert rules(fw_result) == {"STATIC-IOS-015"}
    (fw_found,) = fw_result.findings
    assert "Frameworks/OrnekKit.framework" in fw_found.candidate.description
    assert "_stat" not in fw_found.candidate.fingerprint_key

    # Tersi: çerçevenin bildirimi ana uygulama için sayılmaz.
    app_missing = make_ipa(
        tmp_path / "app.ipa",
        binary=build_macho((*SAFE_IMPORTS, "_stat")),
        files={
            "Frameworks/OrnekKit.framework/OrnekKit": build_macho(),
            "Frameworks/OrnekKit.framework/PrivacyInfo.xcprivacy": file_ts,
        },
    )
    app_result = analyze(app_missing)
    assert rules(app_result) == {"STATIC-IOS-015"}
    (app_found,) = app_result.findings
    assert "- Ana uygulama" in app_found.candidate.description


def test_resource_bundle_manifest_counts_for_app(tmp_path: Path) -> None:
    binary = build_macho((*SAFE_IMPORTS, "_mach_absolute_time", "_statfs"))
    files = {
        "SdkA.bundle/PrivacyInfo.xcprivacy": _privacy_manifest(
            ("NSPrivacyAccessedAPICategorySystemBootTime", ["35F9.1"])
        ),
        "SdkB.bundle/PrivacyInfo.xcprivacy": _privacy_manifest(
            ("NSPrivacyAccessedAPICategoryDiskSpace", ["E174.1"])
        ),
    }
    result = analyze(make_ipa(tmp_path / "a.ipa", binary=binary, files=files))
    assert rules(result) == set()


def test_appex_manifest_is_covered_by_app_manifest(tmp_path: Path) -> None:
    user_defaults = _privacy_manifest(("NSPrivacyAccessedAPICategoryUserDefaults", ["CA92.1"]))
    missing = make_ipa(
        tmp_path / "missing.ipa",
        files={
            "PrivacyInfo.xcprivacy": user_defaults,
            "PlugIns/Paylas.appex/Paylas": build_macho((*SAFE_IMPORTS, "_OBJC_CLASS_$_NSUserDefaults")),
        },
    )
    res_missing = analyze(missing)
    assert rules(res_missing) == set()

    declared = make_ipa(
        tmp_path / "declared.ipa",
        files={
            "PlugIns/Paylas.appex/Paylas": build_macho((*SAFE_IMPORTS, "_OBJC_CLASS_$_NSUserDefaults")),
            "PlugIns/Paylas.appex/PrivacyInfo.xcprivacy": user_defaults,
        },
    )
    assert rules(analyze(declared)) == set()


def test_appex_manifest_does_not_cover_app(tmp_path: Path) -> None:
    user_defaults = _privacy_manifest(("NSPrivacyAccessedAPICategoryUserDefaults", ["CA92.1"]))
    ipa = make_ipa(
        tmp_path / "appex-only.ipa",
        binary=build_macho((*SAFE_IMPORTS, "_OBJC_CLASS_$_NSUserDefaults")),
        files={
            "PlugIns/Paylas.appex/Paylas": build_macho(),
            "PlugIns/Paylas.appex/PrivacyInfo.xcprivacy": user_defaults,
        },
    )
    result = analyze(ipa)
    assert rules(result) == {"STATIC-IOS-015"}
    assert "- Ana uygulama" in result.findings[0].candidate.description


def test_appex_manifest_does_not_cover_nested_framework(tmp_path: Path) -> None:
    user_defaults = _privacy_manifest(("NSPrivacyAccessedAPICategoryUserDefaults", ["CA92.1"]))
    ipa = make_ipa(
        tmp_path / "appex-framework.ipa",
        files={
            "PlugIns/Paylas.appex/PrivacyInfo.xcprivacy": user_defaults,
            "PlugIns/Paylas.appex/Frameworks/Kit.framework/Kit": build_macho(
                (*SAFE_IMPORTS, "_OBJC_CLASS_$_NSUserDefaults")
            ),
        },
    )
    result = analyze(ipa)
    assert rules(result) == {"STATIC-IOS-015"}
    assert "PlugIns/Paylas.appex/Frameworks/Kit.framework" in result.findings[0].candidate.description


def test_app_and_two_frameworks_are_one_three_package_finding(tmp_path: Path) -> None:
    ipa = make_ipa(
        tmp_path / "three.ipa",
        binary=build_macho((*SAFE_IMPORTS, "_stat")),
        files={
            "Frameworks/A.framework/A": build_macho((*SAFE_IMPORTS, "_mach_absolute_time")),
            "Frameworks/B.framework/B": build_macho((*SAFE_IMPORTS, "_statfs")),
        },
    )
    result = analyze(ipa)
    assert rules(result) == {"STATIC-IOS-015"}
    assert len(result.findings) == 1
    finding = result.findings[0].candidate
    assert "3 paket" in finding.title
    description = finding.description
    assert "- Ana uygulama" in description
    assert "- Frameworks/A.framework" in description
    assert "- Frameworks/B.framework" in description


def test_privacy_fingerprint_is_stable_when_missing_packages_change(tmp_path: Path) -> None:
    app = make_ipa(tmp_path / "app.ipa", binary=build_macho((*SAFE_IMPORTS, "_stat")))
    with_framework = make_ipa(
        tmp_path / "with-framework.ipa",
        binary=build_macho((*SAFE_IMPORTS, "_stat")),
        files={"Frameworks/A.framework/A": build_macho((*SAFE_IMPORTS, "_statfs"))},
    )
    first = analyze(app).findings[0].candidate.fingerprint_key
    second = analyze(with_framework).findings[0].candidate.fingerprint_key
    assert first == second


def test_privacy_list_truncates_after_forty_lines(tmp_path: Path) -> None:
    imports = (*SAFE_IMPORTS, "_stat", "_mach_absolute_time", "_statfs", "_OBJC_CLASS_$_NSUserDefaults")
    files = {f"Frameworks/Kit{index}.framework/Kit{index}": build_macho(imports) for index in range(9)}
    result = analyze(make_ipa(tmp_path / "many.ipa", files=files))
    description = result.findings[0].candidate.description
    assert "… ve 5 satır daha" in description
    assert "Frameworks/Kit7.framework" in description
    assert "Frameworks/Kit8.framework" not in description


def test_privacy_list_keeps_forty_lines_without_truncation(tmp_path: Path) -> None:
    imports = (*SAFE_IMPORTS, "_stat", "_mach_absolute_time", "_statfs", "_OBJC_CLASS_$_NSUserDefaults")
    files = {f"Frameworks/Kit{index}.framework/Kit{index}": build_macho(imports) for index in range(8)}
    result = analyze(make_ipa(tmp_path / "forty.ipa", files=files))
    description = result.findings[0].candidate.description
    assert "… ve" not in description
    assert "Frameworks/Kit7.framework" in description


def test_broken_privacy_manifest_skips_package_and_adds_limitation(tmp_path: Path) -> None:
    binary = build_macho((*SAFE_IMPORTS, "_stat"))
    ipa = make_ipa(tmp_path / "broken.ipa", binary=binary, files={"PrivacyInfo.xcprivacy": b"<?xml bozuk"})
    result = analyze(ipa)
    assert "STATIC-IOS-015" not in rules(result)
    assert not result.complete
    assert any("PrivacyInfo.xcprivacy" in line for line in result.limitations)

    # Bozuk çerçeve bildirimi ana uygulamanın bulgusunu engellemez.
    mixed = make_ipa(
        tmp_path / "mixed.ipa",
        binary=build_macho((*SAFE_IMPORTS, "_mach_absolute_time")),
        files={
            "Frameworks/Bozuk.framework/Bozuk": build_macho((*SAFE_IMPORTS, "_stat")),
            "Frameworks/Bozuk.framework/PrivacyInfo.xcprivacy": b"plist degil",
        },
    )
    mixed_res = analyze(mixed)
    assert rules(mixed_res) == {"STATIC-IOS-015"}
    (found,) = mixed_res.findings
    assert "SystemBootTime" in found.candidate.description
    assert "Bozuk.framework" not in found.candidate.fingerprint_key
    assert any("Frameworks/Bozuk.framework/PrivacyInfo.xcprivacy" in line for line in mixed_res.limitations)


def test_two_binaries_in_same_package_produce_single_finding(tmp_path: Path) -> None:
    ipa = make_ipa(
        tmp_path / "two.ipa",
        binary=build_macho((*SAFE_IMPORTS, "_stat")),
        files={"Frameworks/libyardimci.dylib": build_macho((*SAFE_IMPORTS, "_mach_absolute_time"))},
    )
    result = analyze(ipa)
    assert rules(result) == {"STATIC-IOS-015"}
    (found,) = result.findings
    assert "FileTimestamp" in found.candidate.description
    assert "SystemBootTime" in found.candidate.description
    assert "_stat" in found.candidate.description
    assert "_mach_absolute_time" in found.candidate.description
    assert "_stat" not in found.candidate.fingerprint_key
    assert "_mach_absolute_time" not in found.candidate.fingerprint_key


# ---------------------------------------------------------------- STATIC-IOS-016 / 017
@pytest.mark.parametrize(
    ("info", "expected"),
    [
        ({"DTPlatformVersion": "25.4"}, {"STATIC-IOS-016"}),
        ({"DTPlatformVersion": "26.0"}, set()),
        ({"MinimumOSVersion": "12.4"}, {"STATIC-IOS-017"}),
        ({"MinimumOSVersion": "13.0"}, set()),
    ],
)
def test_sdk_and_min_os_boundaries(tmp_path: Path, info: dict[str, Any], expected: set[str]) -> None:
    result = analyze(make_ipa(tmp_path / "a.ipa", info=info))
    assert rules(result) == expected
    for item in result.findings:
        assert item.candidate.confidence is Confidence.CONFIRMED


def test_sdk_and_min_os_respect_config_thresholds(tmp_path: Path) -> None:
    ipa = make_ipa(tmp_path / "a.ipa", info={"DTPlatformVersion": "19.0", "MinimumOSVersion": "14.0"})
    ctx = StaticContext(StaticSection(required_ios_sdk=20, required_ios_min=15))
    result = IosStaticAnalyzer().analyze(ipa, ctx)
    assert rules(result) == {"STATIC-IOS-016", "STATIC-IOS-017"}


def test_sdk_falls_back_to_dtsdkname(tmp_path: Path) -> None:
    old = analyze(make_ipa(tmp_path / "old.ipa", info={"DTSDKName": "iphoneos18.2"}))
    assert rules(old) == {"STATIC-IOS-016"}
    assert old.findings[0].candidate.confidence is Confidence.CONFIRMED

    ok = analyze(make_ipa(tmp_path / "ok.ipa", info={"DTSDKName": "iphoneos26.0"}))
    assert rules(ok) == set()

    # DTPlatformVersion varsa DTSDKName'e düşülmez.
    preferred = analyze(
        make_ipa(tmp_path / "pref.ipa", info={"DTPlatformVersion": "26.0", "DTSDKName": "iphoneos18.2"})
    )
    assert rules(preferred) == set()


def test_missing_or_unparseable_sdk_and_min_os_produce_no_finding(tmp_path: Path) -> None:
    minimal = {
        "CFBundleExecutable": "Ornek",
        "CFBundleIdentifier": "test.aegis.ornek",
    }
    assert rules(analyze(_ipa_with_raw_info(tmp_path / "none.ipa", minimal))) == set()
    unparseable = minimal | {"DTPlatformVersion": "belirsiz", "DTSDKName": "iphoneos"}
    assert rules(analyze(_ipa_with_raw_info(tmp_path / "bad.ipa", unparseable))) == set()


# ---------------------------------------------------------------- simülatör ve .app eşliği
def test_simulator_build_skips_all_store_rules(tmp_path: Path) -> None:
    binary = build_macho((*SAFE_IMPORTS, "_stat", "_mach_absolute_time"), platform=7)
    info = {"DTPlatformVersion": "18.2", "MinimumOSVersion": "12.0"}
    result = analyze(make_ipa(tmp_path / "sim.ipa", info=info, binary=binary))
    assert rules(result) == set()


def test_app_folder_and_ipa_produce_identical_store_findings(tmp_path: Path) -> None:
    ipa = make_ipa(
        tmp_path / "store.ipa",
        info={"DTPlatformVersion": "25.0", "MinimumOSVersion": "12.0"},
        binary=build_macho((*SAFE_IMPORTS, "_stat")),
        files={
            "Frameworks/OrnekKit.framework/OrnekKit": build_macho((*SAFE_IMPORTS, "_statfs")),
            "Yardim.bundle/PrivacyInfo.xcprivacy": _privacy_manifest(
                ("NSPrivacyAccessedAPICategorySystemBootTime", ["35F9.1"])
            ),
        },
    )
    with zipfile.ZipFile(ipa) as archive:
        archive.extractall(tmp_path)
    folder = tmp_path / "Payload" / "Ornek.app"
    ipa_result = analyze(ipa)
    folder_result = analyze(folder)
    assert rules(ipa_result) == {"STATIC-IOS-015", "STATIC-IOS-016", "STATIC-IOS-017"}
    assert folder_result.findings == ipa_result.findings


def test_broken_app_manifest_also_silences_extension(tmp_path: Path) -> None:
    """Uygulamanın bildirimi okunamıyorsa uzantıyı karşılayıp karşılamadığı bilinemez."""
    files = {
        "PrivacyInfo.xcprivacy": b"bozuk",
        "PlugIns/Paylas.appex/Paylas": build_macho((*SAFE_IMPORTS, "_stat")),
    }
    assert rules(analyze(make_ipa(tmp_path / "a.ipa", files=files))) == set()
