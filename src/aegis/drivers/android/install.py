"""APK kurulumu — TDD-2 §6.4.

1. Girdi tipi: `.apk` (ZIP + AndroidManifest.xml), split klasörü, `.apks`/`.xapk`/`.apkm`, `.aab`
   (`core.apk_package` klasöre açar). Parçalı uygulamada cihazın ABI'sine ve API'sine uyanlar kurulur.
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

from aegis.core.apk_package import BUNDLE, PACKAGE_SUFFIXES, has_obb, split_apks, unpack
from aegis.core.errors import ConfigError, InstallFailed
from aegis.core.models import DeviceInfo, PreflightCheck
from aegis.drivers.android.adb import AdbClient, install_failure_code

_VERSION_CODE = re.compile(r"versionCode=(\d+)")
_NS = "{http://schemas.android.com/apk/res/android}"
_ABI_DIR = re.compile(r"^lib/([^/]+)/[^/]+\.so$")
# Cihaz ABI'si → çalıştırabildiği ABI'ler (emülatörler arm çevirisi yapabilir, ama burada garanti etmiyoruz)
_COMPATIBLE: dict[str, frozenset[str]] = {
    "x86_64": frozenset({"x86_64", "x86"}),
    "x86": frozenset({"x86"}),
    "arm64-v8a": frozenset({"arm64-v8a", "armeabi-v7a", "armeabi"}),
    "armeabi-v7a": frozenset({"armeabi-v7a", "armeabi"}),
}
# Parça seçiminde sıra: cihazın kendi ABI'si, çalıştırabildikleri, sonra çeviriyle çalışabilecek ARM parçaları
_ABI_PREFERENCE = ("arm64-v8a", "x86_64", "armeabi-v7a", "x86", "armeabi")
_ABI_CONFIG = re.compile(r"config[._](?P<abi>arm64_v8a|armeabi_v7a|armeabi|x86_64|x86)$")


class ArtifactKind(StrEnum):
    APK = "apk"
    SPLIT_DIR = "split_dir"
    ARCHIVE = "archive"  # .apks, .xapk, .apkm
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
    obb: bool = False  # pakette kurulmayan OBB verisi var
    internet: bool | None = None  # INTERNET izni isteniyor mu; None: bilinmiyor
    required_features: tuple[str, ...] = ()  # manifestin şart koştuğu donanım (ör. android.hardware.nfc)
    permissions: tuple[str, ...] = ()  # manifestin istediği izinler
    label: str | None = None  # uygulama adı: sistem diyaloğunun hangi uygulamaya ait olduğunu ayırt eder


def detect_artifact_kind(path: Path) -> ArtifactKind:
    if path.is_dir():
        if any(path.glob("*.apk")):
            return ArtifactKind.SPLIT_DIR
        raise ConfigError(f"{path}: klasörde .apk yok")
    if not path.is_file():
        raise ConfigError(f"uygulama dosyası bulunamadı: {path}")
    suffix = path.suffix.lower()
    if suffix == BUNDLE:
        return ArtifactKind.AAB
    if suffix in PACKAGE_SUFFIXES:
        return ArtifactKind.ARCHIVE
    if not zipfile.is_zipfile(path):
        raise ConfigError(f"{path}: ZIP/APK değil")
    try:
        with zipfile.ZipFile(path) as archive:
            names = archive.namelist()
    except (zipfile.BadZipFile, OSError) as exc:
        raise ConfigError(f"{path}: ZIP dizini okunamadı, dosya bozuk olabilir: {exc}") from exc
    if "AndroidManifest.xml" not in names:
        raise ConfigError(f"{path}: AndroidManifest.xml yok (APK değil)")
    return ArtifactKind.APK


def apk_paths(path: Path) -> list[Path]:
    """Uygulamanın bütün APK'ları, temel APK başta; cihaza uyanları `select_splits` seçer."""
    if detect_artifact_kind(path) is ArtifactKind.APK:
        return [path]
    return split_apks(unpack(path))


@dataclass(frozen=True)
class _Split:
    path: Path
    name: str  # manifest'teki `split`; temel APK'da boş
    min_sdk: int


def select_splits(apks: Sequence[Path], device: DeviceInfo) -> list[Path]:
    """Cihaza uyan parçalar. Aynı parçanın birden çok sürümü varsa (bundletool, farklı minSdk) cihazın
    çalıştırdığı en yenisi; işlemci parçalarından modül başına en uygun tek ABI. Dil ve yoğunluk parçalarının
    hepsi kurulur: Android uygun olanı kendi seçer."""
    api = device.api_level
    by_name: dict[str, _Split] = {}
    for split in (_read_split(p) for p in apks):
        if split.name and api is not None and split.min_sdk > api:
            continue
        current = by_name.get(split.name)
        if current is None or _fits_better(split, current, api):
            by_name[split.name] = split
    if "" not in by_name:
        raise ConfigError(f"{apks[0].parent}: temel APK yok, yalnızca parçalar var")
    order = _abi_order(device.abi)
    best: dict[str, str] = {}  # modül → seçilen ABI parçasının adı
    for name in by_name:
        match = _ABI_CONFIG.search(name)
        if match is None:
            continue
        module = name[: match.start()]
        chosen = best.get(module)
        if chosen is None or _abi_rank(name, order) < _abi_rank(chosen, order):
            best[module] = name
    kept = [s for n, s in by_name.items() if _ABI_CONFIG.search(n) is None or n in best.values()]
    return [s.path for s in sorted(kept, key=lambda s: s.name)]


def _fits_better(new: _Split, old: _Split, api: int | None) -> bool:
    if api is None:
        return new.min_sdk < old.min_sdk
    if (new.min_sdk <= api) != (old.min_sdk <= api):
        return new.min_sdk <= api
    # İkisi de uyuyorsa yenisi; hiçbiri uymuyorsa en düşüğü (uyumsuzluğu `check_compat` bildirir)
    return new.min_sdk > old.min_sdk if new.min_sdk <= api else new.min_sdk < old.min_sdk


def _abi_order(abi: str | None) -> tuple[str, ...]:
    supported = _COMPATIBLE.get(abi or "", frozenset({abi or ""}))
    native = [a for a in _ABI_PREFERENCE if a in supported]
    native.sort(key=lambda a: a != abi)
    return (*native, *(a for a in _ABI_PREFERENCE if a not in supported))


def _abi_rank(name: str, order: tuple[str, ...]) -> int:
    match = _ABI_CONFIG.search(name)
    assert match is not None
    return order.index(match["abi"].replace("_", "-") if match["abi"] != "x86_64" else "x86_64")


def _read_split(path: Path) -> _Split:
    apk = _open_apk(path)
    root = apk.get_android_manifest_xml()
    return _Split(path, str(root.get("split") or ""), _int(apk.get_min_sdk_version()) or 1)


def _open_apk(path: Path) -> Any:
    from androguard.core.apk import APK  # ağır içe aktarma: yalnızca gerektiğinde
    from loguru import logger

    logger.disable("androguard")  # androguard DEBUG gürültüsünü kapat
    try:
        return APK(str(path))
    except Exception as exc:  # androguard kendi istisna türlerini kullanır
        raise ConfigError(f"{path}: APK okunamadı: {type(exc).__name__}: {exc}") from exc


def read_apk_meta(path: Path) -> ApkMeta:
    parts = apk_paths(path)
    apk = _open_apk(parts[0])
    if not apk.is_valid_APK():
        raise ConfigError(f"{path}: geçerli bir APK değil")
    names = [*apk.get_files(), *(n for part in parts[1:] for n in _members(part))]
    abis = sorted({m.group(1) for name in names if (m := _ABI_DIR.match(name))})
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
        obb=has_obb(parts[0].parent),
        internet="android.permission.INTERNET" in apk.get_permissions(),
        required_features=required_features(apk.get_android_manifest_xml()),
        permissions=tuple(sorted(apk.get_permissions())),
        label=_app_label(apk),
    )


def _members(path: Path) -> list[str]:
    try:
        with zipfile.ZipFile(path) as archive:
            return archive.namelist()
    except (zipfile.BadZipFile, OSError) as exc:
        raise ConfigError(f"{path}: APK okunamadı: {exc}") from exc


def _app_label(apk: Any) -> str | None:
    """Varsayılan dildeki uygulama adı; kaynak çözülemezse None (karşılaştırma yapılmaz)."""
    try:
        name = apk.get_app_name()
    except Exception:  # androguard kaynak tablosunu okuyamadı
        return None
    return str(name).strip() or None


def required_features(manifest: Any) -> tuple[str, ...]:
    """`uses-feature` satırlarından şart koşulan donanım; `required` yazılmamışsa Android şart sayar."""
    return tuple(
        name
        for tag in manifest.iter("uses-feature")
        if (name := str(tag.get(f"{_NS}name") or "")).startswith("android.hardware.")
        and str(tag.get(f"{_NS}required")).lower() != "false"
    )


def missing_features(required: tuple[str, ...], listing: str) -> list[str]:
    """`pm list features` çıktısında olmayanlar. Çıktı okunamadıysa eksik var denmez."""
    present = {
        line.removeprefix("feature:").split("=", 1)[0].strip()
        for line in listing.splitlines()
        if line.startswith("feature:")
    }
    return sorted(set(required) - present) if present else []


def runs_translated(meta: ApkMeta, abi: str) -> bool:
    """APK'da cihaz işlemcisinin kendi çalıştırdığı kod yok: çalışıyorsa ARM çevirisiyle çalışıyordur."""
    return bool(meta.abis and abi) and not set(meta.abis) & _COMPATIBLE.get(abi, frozenset({abi}))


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
        ok = not runs_translated(meta, device.abi)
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
    if meta.obb:
        checks.append(
            PreflightCheck(
                name="apk_obb",
                ok=False,
                severity="warning",
                detail="pakette OBB veri dosyası var; araç onu kurmaz, uygulama açılışta indirebilir",
                fix_hint="OBB'yi cihazda /sdcard/Android/obb/<paket>/ altına kendiniz kopyalayın",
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
            if not uninstall(adb, package):
                raise InstallFailed(
                    "cihazda aynı paket farklı imzayla kurulu ve kaldırılamadı; "
                    "uygulamayı cihazdan elle kaldırın",
                    code=code,
                )
            uninstalled = True
        elif code == "INSTALL_FAILED_UPDATE_INCOMPATIBLE" and uninstalled:
            raise InstallFailed(
                "eski sürüm kaldırıldı ama cihaz imzayı yine reddediyor; uygulama başka bir kullanıcı "
                "profilinde kurulu olabilir",
                code=code,
            )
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
