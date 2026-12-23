"""Info.plist, yetki (entitlement) ve imza profili kuralları — ADR 0051 §3; TDD-1 §13.4."""

from __future__ import annotations

import plistlib
import re
import struct
from collections.abc import Iterator, Mapping
from typing import Any
from xml.parsers.expat import ExpatError

from aegis.core.findings import Confidence
from aegis.static.base import StaticFinding, StaticLocation, finding

MAX_FLATTEN = 50_000
# Bu anahtarlardan biri varsa iOS 10 ve üstü NSAllowsArbitraryLoads'u, değerine bakmadan, yok sayar.
ATS_TARGETED = (
    "NSAllowsArbitraryLoadsInWebContent",
    "NSAllowsArbitraryLoadsForMedia",
    "NSAllowsLocalNetworking",
)
_LOCAL_HOST = re.compile(r"^(?:localhost|127\.|10\.|192\.168\.|172\.(?:1[6-9]|2\d|3[01])\.|\[?::1)|\.local$")

# İzin isteyen sınıf → Info.plist'te bulunması gereken açıklamalardan en az biri. Açıklama yoksa sistem
# uygulamayı ilk erişimde kapatır ya da isteği reddeder.
PERMISSION_CLASSES: dict[str, tuple[str, ...]] = {
    "AVCaptureDevice": ("NSCameraUsageDescription", "NSMicrophoneUsageDescription"),
    "CBCentralManager": ("NSBluetoothAlwaysUsageDescription",),
    "CLLocationManager": (
        "NSLocationWhenInUseUsageDescription",
        "NSLocationAlwaysAndWhenInUseUsageDescription",
        "NSLocationAlwaysUsageDescription",
    ),
    "CMMotionActivityManager": ("NSMotionUsageDescription",),
    "CNContactStore": ("NSContactsUsageDescription",),
    "EKEventStore": (
        "NSCalendarsUsageDescription",
        "NSCalendarsFullAccessUsageDescription",
        "NSCalendarsWriteOnlyAccessUsageDescription",
        "NSRemindersUsageDescription",
        "NSRemindersFullAccessUsageDescription",
    ),
    "HKHealthStore": ("NSHealthShareUsageDescription", "NSHealthUpdateUsageDescription"),
    "PHPhotoLibrary": ("NSPhotoLibraryUsageDescription", "NSPhotoLibraryAddUsageDescription"),
    "SFSpeechRecognizer": ("NSSpeechRecognitionUsageDescription",),
}


def load_plist(data: bytes) -> Any | None:
    """XML ya da ikili plist; bozuksa None. plistlib varlık (entity) tanımlarını reddeder."""
    try:
        return plistlib.loads(data)
    except (
        plistlib.InvalidFileException,
        ExpatError,
        struct.error,
        ValueError,
        TypeError,
        KeyError,
        IndexError,
        AttributeError,
        OverflowError,
        RecursionError,
    ):
        return None


def profile_plist(data: bytes) -> dict[str, Any] | None:
    """`embedded.mobileprovision`: imzalı zarfın içindeki düz plist. İmza doğrulanmaz."""
    start, end = data.find(b"<?xml"), data.rfind(b"</plist>")
    if start < 0 or end < start:
        return None
    parsed = load_plist(data[start : end + len(b"</plist>")])
    return parsed if isinstance(parsed, dict) else None


def profile_kind(profile: Mapping[str, Any]) -> str:
    if as_dict(profile.get("Entitlements")).get("get-task-allow") is True:
        return "development"
    if profile.get("ProvisionsAllDevices") is True:
        return "enterprise"
    return "ad-hoc" if profile.get("ProvisionedDevices") else "app-store"


def as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def as_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def flatten(value: Any) -> str:
    """Plist'i sır taraması için `anahtar = değer` satırlarına çevirir."""
    lines: list[str] = []
    for key, text in _scalars(value, "", 0):
        if len(lines) >= MAX_FLATTEN:
            break
        lines.append(f"{key} = {text}" if key else text)
    return "\n".join(lines)


def _scalars(value: Any, key: str, depth: int) -> Iterator[tuple[str, str]]:
    if depth > 50:
        return
    if isinstance(value, dict):
        for name, child in value.items():
            yield from _scalars(child, str(name), depth + 1)
    elif isinstance(value, list):
        for child in value:
            yield from _scalars(child, key, depth + 1)
    elif isinstance(value, str):
        yield key, value


def ats_rules(info: Mapping[str, Any], path: str, min_os: tuple[int, ...]) -> list[StaticFinding]:
    ats = as_dict(info.get("NSAppTransportSecurity"))
    out = []
    ignored = min_os >= (10,) and any(key in ats for key in ATS_TARGETED)
    if ats.get("NSAllowsArbitraryLoads") is True and not ignored:
        out.append(
            finding(
                "STATIC-IOS-001",
                "Şifresiz bağlantıya her adres için izin verilmiş (ATS kapalı)",
                "NSAllowsArbitraryLoads=true: uygulama her sunucuya şifresiz HTTP ile bağlanabilir ve zayıf "
                "TLS ayarları kabul edilir. İstisnayı kaldırın ya da yalnız gereken alan adlarıyla sınırlayın.",
                StaticLocation(file=path, element="NSAllowsArbitraryLoads"),
                cwe="CWE-319",
                masvs="MASVS-NETWORK-1",
            )
        )
    for key, what in (
        ("NSAllowsArbitraryLoadsInWebContent", "Web görünümlerinde"),
        ("NSAllowsArbitraryLoadsForMedia", "Ses ve videoda"),
    ):
        if ats.get(key) is True:
            out.append(
                finding(
                    "STATIC-IOS-003",
                    f"{what} şifresiz bağlantıya izin verilmiş",
                    f"{key}=true: içerik şifresiz HTTP ile yüklenebilir ve ağdaki biri onu değiştirebilir.",
                    StaticLocation(file=path, element=key),
                    cwe="CWE-319",
                    masvs="MASVS-NETWORK-1",
                )
            )
    for domain, raw in sorted(as_dict(ats.get("NSExceptionDomains")).items()):
        rule = as_dict(raw)
        problems = _domain_problems(rule)
        if not problems or _LOCAL_HOST.search(domain.lower()):
            continue
        scope = " ve alt alan adları" if rule.get("NSIncludesSubdomains") is True else ""
        out.append(
            finding(
                "STATIC-IOS-002",
                f"Ağ güvenliği istisnası: {domain}",
                f"{domain}{scope} için ATS gevşetilmiş: {', '.join(problems)}.",
                StaticLocation(file=path, element=f"NSExceptionDomains {domain}"),
                cwe="CWE-319",
                masvs="MASVS-NETWORK-1",
            )
        )
    return out


def _domain_problems(rule: Mapping[str, Any]) -> list[str]:
    def value(name: str) -> Any:
        return rule.get(f"NSException{name}", rule.get(f"NSThirdPartyException{name}"))

    out = []
    if value("AllowsInsecureHTTPLoads") is True:
        out.append("şifresiz HTTP serbest")
    if value("MinimumTLSVersion") in ("TLSv1.0", "TLSv1.1"):
        out.append(f"en düşük sürüm {value('MinimumTLSVersion')}")
    if value("RequiresForwardSecrecy") is False:
        out.append("ileri gizlilik (forward secrecy) istenmiyor")
    return out


def url_schemes(info: Mapping[str, Any]) -> list[str]:
    out = {
        scheme.strip().lower()
        for entry in as_list(info.get("CFBundleURLTypes"))
        for scheme in as_list(as_dict(entry).get("CFBundleURLSchemes"))
        if isinstance(scheme, str) and scheme.strip()
    }
    return sorted(out)


def info_rules(info: Mapping[str, Any], path: str) -> list[StaticFinding]:
    """Yalnız ana uygulamanın Info.plist'i."""
    out = [
        finding(
            "STATIC-IOS-004",
            f"Özel URL şeması: {scheme}://",
            "Başka uygulamalar ve web sayfaları uygulamayı bu adresle açabilir; aynı şemayı başka bir "
            "uygulama da sahiplenebilir. Gelen veriyi doğrulayın, oturum belirtecini bu yolla taşımayın.",
            StaticLocation(file=path, element=f"CFBundleURLSchemes {scheme}"),
            cwe="CWE-939",
            masvs="MASVS-PLATFORM-1",
        )
        for scheme in url_schemes(info)
    ]
    usage = {k: v for k, v in sorted(info.items()) if k.startswith("NS") and k.endswith("UsageDescription")}
    if usage:
        out.append(
            finding(
                "STATIC-IOS-009",
                f"Uygulama {len(usage)} hassas izin istiyor",
                "İzin açıklamaları:\n" + "\n".join(f"- {k}: {str(v)[:200]}" for k, v in usage.items()),
                StaticLocation(file=path, element="UsageDescription"),
                masvs="MASVS-PRIVACY-1",
            )
        )
    for key, value in usage.items():
        if not str(value).strip():
            out.append(
                finding(
                    "STATIC-IOS-010",
                    f"İzin açıklaması boş: {key}",
                    "Kullanıcıya iznin nedeni gösterilmiyor; App Store incelemesi boş açıklamayı reddeder.",
                    StaticLocation(file=path, element=key),
                    masvs="MASVS-PRIVACY-1",
                )
            )
    if info.get("UIFileSharingEnabled") is True:
        out.append(
            finding(
                "STATIC-IOS-013",
                "Belgeler klasörü dışarıya açık",
                "UIFileSharingEnabled=true: Documents klasöründeki her dosya bilgisayardan ve Dosyalar "
                "uygulamasından okunabilir. Veritabanı ve oturum bilgisi orada durmamalı.",
                StaticLocation(file=path, element="UIFileSharingEnabled"),
                cwe="CWE-552",
                masvs="MASVS-STORAGE-2",
            )
        )
    return out


def missing_usage(info: Mapping[str, Any], imports: frozenset[str], path: str) -> list[StaticFinding]:
    out = []
    for cls, keys in PERMISSION_CLASSES.items():
        if f"_OBJC_CLASS_$_{cls}" not in imports or any(key in info for key in keys):
            continue
        out.append(
            finding(
                "STATIC-IOS-010",
                f"İzin açıklaması eksik: {cls}",
                f"Kod {cls} sınıfını kullanıyor ama Info.plist'te {' ya da '.join(keys)} yok. İzin istenirse "
                "sistem isteği reddeder ya da uygulamayı kapatır. Sınıf yalnız izin gerektirmeyen bir iş "
                "için kullanılıyorsa sorun yoktur.",
                StaticLocation(file=path, element=cls),
                confidence=Confidence.POSSIBLE,
                masvs="MASVS-PRIVACY-1",
            )
        )
    return out


def entitlement_rules(entitlements: Mapping[str, Any], path: str) -> list[StaticFinding]:
    out = []
    if entitlements.get("get-task-allow") is True:
        out.append(
            finding(
                "STATIC-IOS-005",
                "Uygulamaya hata ayıklayıcı bağlanabilir (get-task-allow)",
                "get-task-allow=true: aynı aygıttaki bir hata ayıklayıcı uygulamanın belleğini okuyup "
                "değiştirebilir. Geliştirme imzasında olağandır; kullanıcılara dağıtılan pakette olmamalı.",
                StaticLocation(file=path, element="get-task-allow"),
                cwe="CWE-489",
                masvs="MASVS-RESILIENCE-2",
            )
        )
    if entitlements.get("com.apple.developer.default-data-protection") == "NSFileProtectionNone":
        out.append(
            finding(
                "STATIC-IOS-008",
                "Dosyalar aygıt kilitliyken de okunabilir",
                "Varsayılan veri koruması NSFileProtectionNone: uygulamanın dosyaları ekran kilidiyle "
                "korunmaz. En az NSFileProtectionCompleteUntilFirstUserAuthentication kullanın.",
                StaticLocation(file=path, element="com.apple.developer.default-data-protection"),
                cwe="CWE-311",
                masvs="MASVS-STORAGE-1",
            )
        )
    return out


def associated_domains(entitlements: Mapping[str, Any]) -> list[str]:
    out = set()
    for item in as_list(entitlements.get("com.apple.developer.associated-domains")):
        if isinstance(item, str) and item.startswith("applinks:"):
            host = item.removeprefix("applinks:").split("?", 1)[0].strip().lower()
            if host:
                out.add(host)
    return sorted(out)


def version_tuple(value: Any) -> tuple[int, ...]:
    return tuple(int(part) for part in re.findall(r"\d+", str(value or ""))[:3])
