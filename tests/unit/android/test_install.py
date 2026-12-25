from __future__ import annotations

import zipfile
from dataclasses import replace
from pathlib import Path
from xml.etree import ElementTree

import pytest

from aegis.core.errors import ConfigError, InstallFailed
from aegis.core.models import DeviceInfo, Platform
from aegis.drivers.android import install as install_module
from aegis.drivers.android.app_state import parse_app_uid
from aegis.drivers.android.install import (
    ApkMeta,
    ArtifactKind,
    apk_paths,
    check_compat,
    detect_artifact_kind,
    install,
    installed_version_code,
    read_apk_meta,
    required_features,
    uninstall,
    verify_installed,
)

from .fakes import FakeAdb, done, fixture

AEGIS_APK = (
    Path(__file__).resolve().parents[3]
    / "test-targets/android/AegisTarget/app/build/outputs/apk/debug/app-debug.apk"
)
META = ApkMeta("com.t", "1.0", "3", 26, 34, ("arm64-v8a",), True, "com.t.Main", ("com.t.Main",))
DEVICE = DeviceInfo(
    platform=Platform.ANDROID,
    device_id="emulator-5554",
    os_version="14",
    api_level=34,
    abi="x86_64",
    screen_width=1,
    screen_height=1,
    is_emulator=True,
)


def make_apk(path: Path, manifest: bool = True) -> Path:
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("AndroidManifest.xml" if manifest else "x.txt", b"\x03\x00")
    return path


def test_detect_kinds(tmp_path: Path) -> None:
    assert detect_artifact_kind(make_apk(tmp_path / "a.apk")) is ArtifactKind.APK
    (tmp_path / "x.aab").write_bytes(b"")
    (tmp_path / "x.apks").write_bytes(b"")
    assert detect_artifact_kind(tmp_path / "x.aab") is ArtifactKind.AAB
    assert detect_artifact_kind(tmp_path / "x.apks") is ArtifactKind.ARCHIVE
    split = tmp_path / "split"
    split.mkdir()
    make_apk(split / "base.apk")
    make_apk(split / "split_config.x86_64.apk")
    assert detect_artifact_kind(split) is ArtifactKind.SPLIT_DIR
    assert [p.name for p in apk_paths(split)] == ["base.apk", "split_config.x86_64.apk"]
    assert apk_paths(tmp_path / "a.apk") == [tmp_path / "a.apk"]
    with pytest.raises(ConfigError, match="paket açılamadı"):
        apk_paths(tmp_path / "x.apks")


@pytest.mark.parametrize(
    ("setup", "fragment"),
    [
        ("missing", "bulunamadı"),
        ("notzip", "ZIP/APK değil"),
        ("nomanifest", "AndroidManifest"),
        ("emptydir", ".apk yok"),
    ],
)
def test_detect_errors(tmp_path: Path, setup: str, fragment: str) -> None:
    target = tmp_path / "t.apk"
    if setup == "notzip":
        target.write_text("hello", encoding="utf-8")
    elif setup == "nomanifest":
        make_apk(target, manifest=False)
    elif setup == "emptydir":
        target = tmp_path / "d"
        target.mkdir()
    with pytest.raises(ConfigError, match=fragment):
        detect_artifact_kind(target)


@pytest.mark.skipif(not AEGIS_APK.is_file(), reason="AegisTarget derlenmemiş (gradlew assembleDebug)")
def test_read_meta_from_aegis_target() -> None:
    meta = read_apk_meta(AEGIS_APK)
    assert meta.package == "com.aegis.target"
    assert (meta.min_sdk, meta.target_sdk) == (26, 34)
    assert meta.debuggable
    assert meta.launcher == "com.aegis.target.LoginActivity"
    assert "com.aegis.target.EditorFragment" not in meta.activities
    assert {"com.aegis.target.MainActivity", "com.aegis.target.SettingsActivity"} <= set(meta.activities)
    assert "x86_64" in meta.abis  # AegisTarget native kütüphane içerir


def _splits(monkeypatch: pytest.MonkeyPatch, parts: dict[str, tuple[str, int]]) -> list[Path]:
    """Dosya adı → (manifest'teki parça adı, minSdk)."""
    monkeypatch.setattr(
        install_module, "_read_split", lambda p: install_module._Split(p, parts[p.name][0], parts[p.name][1])
    )
    return [Path(name) for name in parts]


def test_only_the_devices_splits_are_installed(monkeypatch: pytest.MonkeyPatch) -> None:
    apks = _splits(
        monkeypatch,
        {
            "base-master.apk": ("", 21),
            "base-master_2.apk": ("", 30),
            "base-master_3.apk": ("", 35),
            "base-x86_64.apk": ("config.x86_64", 21),
            "base-x86.apk": ("config.x86", 21),
            "base-arm64_v8a.apk": ("config.arm64_v8a", 21),
            "base-tr.apk": ("config.tr", 21),
            "base-xxhdpi.apk": ("config.xxhdpi", 21),
            "kamera-master.apk": ("kamera", 21),
            "kamera-x86.apk": ("kamera.config.x86", 21),
            "kamera-arm64_v8a.apk": ("kamera.config.arm64_v8a", 21),
        },
    )
    names = [p.name for p in install_module.select_splits(apks, DEVICE)]
    assert names[0] == "base-master_2.apk"  # API 34'ün çalıştırdığı en yeni temel APK, başta
    assert set(names[1:]) == {
        "base-x86_64.apk",
        "base-tr.apk",
        "base-xxhdpi.apk",
        "kamera-master.apk",
        "kamera-x86.apk",  # x86_64 yok: aynı cihazda çalışan x86
    }
    phone = DEVICE.model_copy(update={"abi": "arm64-v8a", "api_level": 26})
    names = [p.name for p in install_module.select_splits(apks, phone)]
    assert names[0] == "base-master.apk"
    assert {"base-arm64_v8a.apk", "kamera-arm64_v8a.apk"} <= set(names)
    assert not {n for n in names if "x86" in n}


def test_arm_only_splits_are_still_installed_on_an_x86_device(monkeypatch: pytest.MonkeyPatch) -> None:
    """Android 11+ emülatörleri ARM'ı çevirerek çalıştırabilir; uyarıyı `check_compat` verir."""
    apks = _splits(
        monkeypatch,
        {
            "base.apk": ("", 21),
            "split_config.armeabi_v7a.apk": ("config.armeabi_v7a", 21),
            "split_config.arm64_v8a.apk": ("config.arm64_v8a", 21),
        },
    )
    names = [p.name for p in install_module.select_splits(apks, DEVICE)]
    assert names == ["base.apk", "split_config.arm64_v8a.apk"]


def test_splits_without_a_base_are_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    apks = _splits(monkeypatch, {"split_config.tr.apk": ("config.tr", 21), "x.apk": ("config.en", 21)})
    with pytest.raises(ConfigError, match="temel APK yok"):
        install_module.select_splits(apks, DEVICE)


def test_too_new_app_keeps_a_base_so_the_api_check_can_report_it(monkeypatch: pytest.MonkeyPatch) -> None:
    apks = _splits(monkeypatch, {"base-master_2.apk": ("", 36), "base-master.apk": ("", 35)})
    assert install_module.select_splits(apks, DEVICE) == [Path("base-master.apk")]


def test_check_compat() -> None:
    checks = {c.name: c for c in check_compat(META, DEVICE)}
    assert checks["apk_min_sdk"].ok
    assert not checks["apk_abi"].ok  # arm64 APK, x86_64 emülatör
    assert checks["apk_abi"].severity == "warning"
    assert checks["apk_debuggable"].ok
    old_device = DEVICE.model_copy(update={"api_level": 24, "abi": "arm64-v8a"})
    blocked = {c.name: c for c in check_compat(META, old_device)}
    assert not blocked["apk_min_sdk"].ok
    assert blocked["apk_min_sdk"].severity == "blocker"
    assert blocked["apk_abi"].ok
    release = ApkMeta("com.t", None, None, None, None, (), False, None, ())
    names = [c.name for c in check_compat(release, DEVICE)]
    assert names == ["apk_debuggable"]
    with_obb = replace(META, obb=True)
    assert "apk_obb" in [c.name for c in check_compat(with_obb, DEVICE)]


def test_install_success_and_grant() -> None:
    adb = FakeAdb()
    adb.responses[("install",)] = [done(fixture("install_success.txt"))]
    assert install(adb, [Path("a.apk")]) == []
    assert adb.calls[-1] == ("install", "-r", "-g", "a.apk")
    adb.responses[("install-multiple",)] = [done("Success\n")]
    install(adb, [Path("a.apk"), Path("b.apk")], grant=False)
    assert adb.calls[-1] == ("install-multiple", "-r", "a.apk", "b.apk")


def test_install_retries_with_flags() -> None:
    adb = FakeAdb()
    adb.responses[("install",)] = [
        done(fixture("install_failed_test_only.txt"), rc=1),
        done(fixture("install_failed_version_downgrade.txt"), rc=1),
        done("Success\n"),
    ]
    assert install(adb, [Path("a.apk")]) == ["-t", "-d"]
    assert adb.calls[-1] == ("install", "-r", "-g", "-t", "-d", "a.apk")


def test_update_incompatible_respects_config() -> None:
    adb = FakeAdb()
    adb.responses[("install",)] = [done(fixture("install_failed_update_incompatible.txt"), rc=1)]
    with pytest.raises(InstallFailed, match="verisini silmemek") as exc:
        install(adb, [Path("a.apk")], package="com.t")
    assert exc.value.code == "INSTALL_FAILED_UPDATE_INCOMPATIBLE"
    adb = FakeAdb()
    adb.responses[("install",)] = [
        done(fixture("install_failed_update_incompatible.txt"), rc=1),
        done("Success\n"),
    ]
    adb.responses[("uninstall",)] = [done("Success\n")]
    install(adb, [Path("a.apk")], package="com.t", allow_uninstall_existing=True)
    assert ("uninstall", "com.t") in adb.calls


def test_other_failures_and_empty() -> None:
    adb = FakeAdb()
    adb.responses[("install",)] = [done(fixture("install_failed_no_matching_abis.txt"), rc=1)]
    with pytest.raises(InstallFailed) as exc:
        install(adb, [Path("a.apk")])
    assert exc.value.code == "INSTALL_FAILED_NO_MATCHING_ABIS"
    adb.responses[("install",)] = [done("", rc=1, stderr="adb: device offline")]
    with pytest.raises(InstallFailed, match="device offline"):
        install(adb, [Path("a.apk")])
    adb.responses[("install",)] = [done(fixture("install_failed_test_only.txt"), rc=1)] * 5
    with pytest.raises(InstallFailed):
        install(adb, [Path("a.apk")])
    with pytest.raises(ConfigError):
        install(adb, [])


def test_verify_and_uninstall() -> None:
    adb = FakeAdb()

    def shell_answer(args: tuple[str, ...]) -> None:
        return None

    adb.responses[("shell",)] = [
        done("package:/data/app/~~x/com.t-1/base.apk\n"),
        done("Packages:\n  Package [com.t]\n    versionCode=3 minSdk=26 targetSdk=34\n"),
        done("package:/data/app/~~x/com.t-1/base.apk\n"),
        done("    versionCode=3 minSdk=26\n"),
        done("", rc=1),
    ]
    assert installed_version_code(adb, "com.t") == "3"
    assert verify_installed(adb, "com.t", "3")
    assert not verify_installed(adb, "com.t", "4")
    adb.responses[("uninstall",)] = [
        done("Success\n"),
        done("Failure [DELETE_FAILED_INTERNAL_ERROR]\n", rc=1),
    ]
    assert uninstall(adb, "com.t")
    assert not uninstall(adb, "com.t")


def test_parse_app_uid() -> None:
    assert parse_app_uid("    uid=10999 gids=[]\n    appId=10207\n") == 10207  # API 34
    assert parse_app_uid("  Package [com.t]:\n    userId=10123\n") == 10123  # API 30
    assert parse_app_uid("bulunamadı") is None


def test_required_features_skip_optional_ones() -> None:
    manifest = ElementTree.fromstring(
        '<manifest xmlns:android="http://schemas.android.com/apk/res/android">'
        '<uses-feature android:name="android.hardware.nfc" android:required="true"/>'
        '<uses-feature android:name="android.hardware.camera"/>'
        '<uses-feature android:name="android.hardware.gps" android:required="false"/>'
        '<uses-feature android:name="android.software.companion_device_setup"/>'
        '<uses-feature android:glEsVersion="0x00030000"/></manifest>'
    )
    assert required_features(manifest) == ("android.hardware.nfc", "android.hardware.camera")
