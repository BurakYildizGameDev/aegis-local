"""APK kurulumu — TDD-2 §6.4.

1. Girdi tipi: `.apk` (ZIP + AndroidManifest.xml), split klasörü / çoklu APK, `.apks`, `.aab`.
2. Meta veri: androguard `APK` (K9: androguard yalnızca burada ve static.android_apk'te).
3. Uyumluluk: minSdk > cihaz API → blocker; ABI uyumsuzluğu → uyarı.
4. Kurulum: `install -r [-g]` / `install-multiple`; INSTALL_FAILED_TEST_ONLY → `-t`,
   VERSION_DOWNGRADE → `-d`, UPDATE_INCOMPATIBLE → yalnızca izin verildiyse kaldır + kur
   (kullanıcının verisi sessizce silinmez).
5. Doğrulama: `pm path` + `dumpsys package` versionCode.
"""

from __future__ import annotations

import re
import zipfile
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any

from aegis.core.errors import ConfigError, InstallFailed
from aegis.core.models import DeviceInfo, PreflightCheck
from aegis.drivers.android.adb import AdbClient, install_failure_code

_VERSION_CODE = re.compile(r"versionCode=(\d+)")
_ABI_DIR = re.compile(r"^lib/([^/]+)/[^/]+\.so$")
# Cihaz ABI'si → çalıştırabildiği ABI'ler (emülatörler arm çevirisi yapabilir, ama burada garanti etmiyoruz)
_COMPATIBLE: dict[str, frozenset[str]] = {
    "x86_64": frozenset({"x86_64", "x86"}),
    "x86": frozenset({"x86"}),
    "arm64-v8a": frozenset({"arm64-v8a", "armeabi-v7a", "armeabi"}),
    "armeabi-v7a": frozenset({"armeabi-v7a", "armeabi"}),
}


class ArtifactKind(StrEnum):
    APK = "apk"
    SPLIT_DIR = "split_dir"
    APKS = "apks"
    AAB = "aab"


@dataclass(frozen=True)
class ApkMeta:
    package: str
    version_name: str | None
    version_code: str | None
    min_sdk: int | None
    target_sdk: int | None
    abis: tuple[str, ...]
    debuggable: bool
    launcher: str | None
    activities: tuple[str, ...]
    label: str | None = None  # uygulama adı: sistem diyaloğunun hangi uygulamaya ait olduğunu ayırt eder


def detect_artifact_kind(path: Path) -> ArtifactKind:
    if path.is_dir():
        if any(path.glob("*.apk")):
            return ArtifactKind.SPLIT_DIR
        raise ConfigError(f"{path}: klasörde .apk yok")
    if not path.is_file():
        raise ConfigError(f"uygulama dosyası bulunamadı: {path}")
    suffix = path.suffix.lower()
    if suffix == ".aab":
        return ArtifactKind.AAB
    if suffix == ".apks":
        return ArtifactKind.APKS
    if not zipfile.is_zipfile(path):
        raise ConfigError(f"{path}: ZIP/APK değil")
    with zipfile.ZipFile(path) as archive:
        if "AndroidManifest.xml" not in archive.namelist():
            raise ConfigError(f"{path}: AndroidManifest.xml yok (APK değil)")
    return ArtifactKind.APK


def apk_paths(path: Path) -> list[Path]:
    kind = detect_artifact_kind(path)
    if kind is ArtifactKind.APK:
        return [path]
    if kind is ArtifactKind.SPLIT_DIR:
        return sorted(path.glob("*.apk"))
    raise ConfigError(f"{path}: {kind.value} henüz desteklenmiyor (bundletool ile APK'ya çevirin)")


def read_apk_meta(path: Path) -> ApkMeta:
    from androguard.core.apk import APK  # ağır içe aktarma: yalnızca gerektiğinde
    from loguru import logger

    logger.disable("androguard")  # androguard DEBUG gürültüsünü kapat
    if detect_artifact_kind(path) is not ArtifactKind.APK:
        path = apk_paths(path)[0]  # split klasörü: temel APK (base.apk ilk sıradadır)
    try:
        apk = APK(str(path))
    except Exception as exc:  # androguard kendi istisna türlerini kullanır
        raise ConfigError(f"{path}: APK okunamadı: {type(exc).__name__}: {exc}") from exc
    if not apk.is_valid_APK():
        raise ConfigError(f"{path}: geçerli bir APK değil")
    abis = sorted({m.group(1) for name in apk.get_files() if (m := _ABI_DIR.match(name))})
    return ApkMeta(
        package=apk.get_package(),
        version_name=apk.get_androidversion_name(),
        version_code=apk.get_androidversion_code(),
        min_sdk=_int(apk.get_min_sdk_version()),
        target_sdk=_int(apk.get_target_sdk_version()),
        abis=tuple(abis),
        debuggable=str(apk.get_attribute_value("application", "debuggable")).lower() == "true",
        launcher=apk.get_main_activity(),
        activities=tuple(apk.get_activities()),
        label=_app_label(apk),
    )


def _app_label(apk: Any) -> str | None:
    """Varsayılan dildeki uygulama adı; kaynak çözülemezse None (karşılaştırma yapılmaz)."""
    try:
        name = apk.get_app_name()
    except Exception:  # androguard kaynak tablosunu okuyamadı
        return None
    return str(name).strip() or None


def check_compat(meta: ApkMeta, device: DeviceInfo) -> list[PreflightCheck]:
    checks: list[PreflightCheck] = []
    api = device.api_level
    if meta.min_sdk is not None and api is not None:
        ok = meta.min_sdk <= api
        checks.append(
            PreflightCheck(
                name="apk_min_sdk",
                ok=ok,
                severity="blocker",
                detail=f"APK minSdk {meta.min_sdk}, cihaz API {api}",
                fix_hint=None if ok else f"API {meta.min_sdk}+ bir emülatör kullanın (ör. aegis34)",
            )
        )
    if meta.abis and device.abi:
        supported = _COMPATIBLE.get(device.abi, frozenset({device.abi}))
        ok = bool(set(meta.abis) & supported)
        checks.append(
            PreflightCheck(
                name="apk_abi",
                ok=ok,
                severity="warning",
                detail=f"APK ABI'leri {', '.join(meta.abis)}; cihaz {device.abi}",
                fix_hint=None
                if ok
                else "APK'nın ABI'sine uygun bir imaj kullanın (ör. arm64 için arm64 imaj)",
            )
        )
    checks.append(
        PreflightCheck(
            name="apk_debuggable",
            ok=meta.debuggable,
            severity="info",
            detail="debuggable"
            if meta.debuggable
            else "debuggable değil: depolama incelemesi ve kolay HTTPS kapalı",
            fix_hint=None if meta.debuggable else "Debug build kullanın",
        )
    )
    return checks


def install(
    adb: AdbClient,
    paths: Sequence[Path],
    *,
    grant: bool = True,
    package: str | None = None,
    allow_uninstall_existing: bool = False,
    timeout_s: float = 300.0,
) -> list[str]:
    """APK(ları) kurar; uygulanan ek bayrakları döndürür. Başarısızsa InstallFailed."""
    if not paths:
        raise ConfigError("kurulacak APK yok")
    extra: list[str] = []
    uninstalled = False
    for _ in range(4):
        args = [
            "install-multiple" if len(paths) > 1 else "install",
            "-r",
            *(["-g"] if grant else []),
            *extra,
            *(str(p) for p in paths),
        ]
        command = adb.run(*args, timeout_s=timeout_s, check=False)
        if command.rc == 0 and "Success" in command.stdout and not install_failure_code(command.output):
            return extra
        code = install_failure_code(command.output)
        if code == "INSTALL_FAILED_TEST_ONLY" and "-t" not in extra:
            extra.append("-t")
        elif code == "INSTALL_FAILED_VERSION_DOWNGRADE" and "-d" not in extra:
            extra.append("-d")
        elif (
            code == "INSTALL_FAILED_UPDATE_INCOMPATIBLE"
            and allow_uninstall_existing
            and package
            and not uninstalled
        ):
            uninstall(adb, package)
            uninstalled = True
        elif code == "INSTALL_FAILED_UPDATE_INCOMPATIBLE":
            raise InstallFailed(
                "cihazda aynı paket farklı imzayla kurulu; verisini silmemek için kaldırılmadı "
                "(platform.android.allow_uninstall_existing: true ile izin verin)",
                code=code,
            )
        else:
            raise InstallFailed(f"kurulum başarısız: {code or command.output[-300:]}", code=code)
    raise InstallFailed("kurulum yeniden denemelerden sonra da başarısız", code=code)


def installed_version_code(adb: AdbClient, package: str) -> str | None:
    path = adb.query("pm", "path", package, check=False)
    if path.rc != 0 or not path.stdout.strip().startswith("package:"):
        return None
    dump = adb.query("dumpsys", "package", package, check=False).stdout
    match = _VERSION_CODE.search(dump)
    return match.group(1) if match else None


def verify_installed(adb: AdbClient, package: str, version_code: str | None) -> bool:
    current = installed_version_code(adb, package)
    return current is not None and (version_code is None or current == version_code)


def uninstall(adb: AdbClient, package: str) -> bool:
    command = adb.run("uninstall", package, check=False, timeout_s=60)
    return command.rc == 0 and "Success" in command.stdout


def _int(value: object) -> int | None:
    try:
        return int(str(value))
    except (TypeError, ValueError):
        return None
