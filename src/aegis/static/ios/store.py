"""iOS App Store hazırlık kuralları: gizlilik bildirimi (015), SDK (016) ve en düşük sürüm (017).

Not: `systemUptime` ve `activeInputModes` yalnız Objective-C seçici adıdır, Mach-O içe aktarma
sembollerinde görünmediği için burada denetlenmez.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import PurePosixPath
from typing import Any

from aegis.core.findings import Confidence
from aegis.static.base import StaticFinding, StaticLocation, finding
from aegis.static.ios import macho, plists

CATEGORY_PREFIX = "NSPrivacyAccessedAPICategory"
MAX_LINES = 40
# Nedeni bildirilmesi gereken API türü → MachOSlice.imports içindeki semboller (baştaki alt çizgiyle).
REQUIRED_REASON_APIS: Mapping[str, frozenset[str]] = {
    "NSPrivacyAccessedAPICategoryFileTimestamp": frozenset(
        {
            "_stat",
            "_fstat",
            "_fstatat",
            "_lstat",
            "_getattrlist",
            "_fgetattrlist",
            "_getattrlistat",
            "_getattrlistbulk",
            "_NSFileCreationDate",
            "_NSFileModificationDate",
            "_NSURLContentModificationDateKey",
            "_NSURLCreationDateKey",
        }
    ),
    "NSPrivacyAccessedAPICategorySystemBootTime": frozenset({"_mach_absolute_time"}),
    "NSPrivacyAccessedAPICategoryDiskSpace": frozenset(
        {
            "_statfs",
            "_statvfs",
            "_fstatfs",
            "_fstatvfs",
            "_NSFileSystemFreeSize",
            "_NSFileSystemSize",
            "_NSURLVolumeAvailableCapacityKey",
            "_NSURLVolumeAvailableCapacityForImportantUsageKey",
            "_NSURLVolumeAvailableCapacityForOpportunisticUsageKey",
            "_NSURLVolumeTotalCapacityKey",
        }
    ),
    "NSPrivacyAccessedAPICategoryUserDefaults": frozenset({"_OBJC_CLASS_$_NSUserDefaults"}),
}


def store_rules(
    info: Mapping[str, Any],
    binaries: Sequence[tuple[str, Sequence[macho.MachOSlice]]],
    files: Iterable[str],
    read: Callable[[str], bytes],
    *,
    required_sdk: int,
    required_min: int,
) -> tuple[list[StaticFinding], list[str]]:
    """App Store kurallarını çalıştırır; bulgular ile atlanan bildirim satırlarını döndürür."""
    findings, skipped = privacy_manifest_rules(binaries, files, read)
    findings += sdk_and_min_os_rules(info, required_sdk=required_sdk, required_min=required_min)
    return findings, skipped


def privacy_manifest_rules(
    binaries: Sequence[tuple[str, Sequence[macho.MachOSlice]]],
    files: Iterable[str],
    read: Callable[[str], bytes],
) -> tuple[list[StaticFinding], list[str]]:
    """STATIC-IOS-015: nedeni bildirilmesi gereken API içe aktarımlarına karşılık bildirim denetimi."""
    declared: dict[str, set[str]] = {}
    broken: set[str] = set()
    skipped: list[str] = []
    for rel in sorted(files):
        path = PurePosixPath(rel)
        if path.name != "PrivacyInfo.xcprivacy" or "_CodeSignature" in path.parts:
            continue
        owner = _owner_package(rel)
        parsed = plists.load_plist(read(rel))
        if not isinstance(parsed, dict):
            broken.add(owner)
            skipped.append(f"{rel}: gizlilik bildirimi okunamadı")
            continue
        declared.setdefault(owner, set()).update(_declared_categories(parsed))

    used: dict[str, dict[str, set[str]]] = {}
    for rel, slices in binaries:
        owner = _owner_package(rel)
        if owner in broken:
            continue
        for item in slices:
            if not item.imports:
                continue
            for category, symbols in REQUIRED_REASON_APIS.items():
                if matched := item.imports & symbols:
                    used.setdefault(owner, {}).setdefault(category, set()).update(matched)

    lines: list[str] = []
    files_hit: list[str] = []
    for owner, categories in sorted(used.items()):
        have = declared.get(owner, set())
        if owner.lower().endswith(".appex"):
            # Apple'ın uzantı için ne istediği açık değil: kendi bildirimi ya da uygulamanınki yeter.
            if "" in broken:
                continue
            have = have | declared.get("", set())
        missing = {cat: syms for cat, syms in sorted(categories.items()) if cat not in have}
        if not missing:
            continue
        files_hit.append(f"{owner}/PrivacyInfo.xcprivacy" if owner else "PrivacyInfo.xcprivacy")
        lines.append(f"- {owner or 'Ana uygulama'}")
        lines += [
            f"  - {cat.removeprefix(CATEGORY_PREFIX)}: {', '.join(sorted(syms))}"
            for cat, syms in missing.items()
        ]
    if not files_hit:
        return [], skipped
    shown = "\n".join(lines[:MAX_LINES])
    more = f"\n… ve {len(lines) - MAX_LINES} satır daha" if len(lines) > MAX_LINES else ""
    return [
        finding(
            "STATIC-IOS-015",
            f"Gizlilik bildiriminde eksik API nedeni: {len(files_hit)} paket",
            "Nedeni bildirilmesi gereken sistem işlevleri kullanılıyor, ancak paketin PrivacyInfo.xcprivacy "
            "dosyasında ilgili tür ya da neden kodu yok. App Store Connect yüklemede ITMS-91053 uyarısı "
            "verebilir. Kütüphanelerdeki eksik, çoğu zaman kütüphanenin güncel sürümüyle giderilir.\n\n"
            f"Eksik türler ve bulunan semboller:\n{shown}{more}",
            StaticLocation(file=files_hit[0], element="NSPrivacyAccessedAPITypes"),
            confidence=Confidence.LIKELY,
            key="privacy-manifest",
            masvs="MASVS-PRIVACY-1",
        )
    ], skipped


def sdk_and_min_os_rules(
    info: Mapping[str, Any], *, required_sdk: int, required_min: int
) -> list[StaticFinding]:
    """STATIC-IOS-016 (SDK sürümü) ve STATIC-IOS-017 (MinimumOSVersion)."""
    out: list[StaticFinding] = []
    sdk = _sdk_version(info)
    if sdk is not None:
        field_name, raw_sdk, major_sdk = sdk
        if major_sdk < required_sdk:
            out.append(
                finding(
                    "STATIC-IOS-016",
                    f"Eski iOS SDK ile derlenmiş: {raw_sdk}",
                    f"Info.plist {field_name}={raw_sdk} (ana sürüm {major_sdk}), App Store'un "
                    f"kabul ettiği en eski SDK sürümünün ({required_sdk}) altında. Güncel Xcode "
                    f"ve iOS {required_sdk}+ SDK ile derleyin.",
                    StaticLocation(file="Info.plist", element=field_name),
                    confidence=Confidence.CONFIRMED,
                    key="ios-sdk",
                    masvs="MASVS-CODE-3",
                )
            )
    raw_min = info.get("MinimumOSVersion")
    major_min = _major_version(raw_min)
    if major_min is not None and major_min < required_min:
        min_text = str(raw_min).strip()
        out.append(
            finding(
                "STATIC-IOS-017",
                f"En düşük iOS sürümü çok eski: {min_text}",
                f"Info.plist MinimumOSVersion={min_text} (ana sürüm {major_min}), desteklenen "
                f"en düşük iOS sürümünün ({required_min}) altında. Eski sürümler güvenlik "
                f"güncellemesi almıyor; dağıtım hedefini en az iOS {required_min} yapın.",
                StaticLocation(file="Info.plist", element="MinimumOSVersion"),
                confidence=Confidence.CONFIRMED,
                key="ios-min-os",
                masvs="MASVS-CODE-3",
            )
        )
    return out


def _owner_package(rel: str) -> str:
    """En içteki `.framework` ya da `.appex` yolu; dışındakiler ana uygulamaya (`""`) aittir."""
    parts = PurePosixPath(rel).parts[:-1]
    for index in range(len(parts) - 1, -1, -1):
        if parts[index].lower().endswith((".framework", ".appex")):
            return "/".join(parts[: index + 1])
    return ""


def _declared_categories(manifest: Mapping[str, Any]) -> set[str]:
    """Bildirimde en az bir geçerli nedeni olan erişilen API türleri."""
    declared: set[str] = set()
    for raw in plists.as_list(manifest.get("NSPrivacyAccessedAPITypes")):
        entry = plists.as_dict(raw)
        api_type = entry.get("NSPrivacyAccessedAPIType")
        reasons = plists.as_list(entry.get("NSPrivacyAccessedAPITypeReasons"))
        if isinstance(api_type, str) and any(isinstance(r, str) and r.strip() for r in reasons):
            declared.add(api_type)
    return declared


def _major_version(value: Any) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    parts = plists.version_tuple(value)
    return parts[0] if parts else None


def _sdk_version(info: Mapping[str, Any]) -> tuple[str, str, int] | None:
    for key in ("DTPlatformVersion", "DTSDKName"):
        raw = info.get(key)
        major = _major_version(raw)
        if major is not None:
            return key, str(raw).strip(), major
    return None
