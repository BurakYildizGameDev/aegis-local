"""Windows MSIX / APPX manifest (`AppxManifest.xml`) statik analizi — ADR 0045.

`STATIC-WIN-011` (`runFullTrust`) ve `STATIC-WIN-012` (geniş kısıtlı yetkiler) bulgularını üretir;
uygulama kimliği, çalıştırılabilir dosyalar, protokoller, dosya uzantıları ve metin dizgelerini çıkarır.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET

from aegis.core.hints import StaticLocation
from aegis.static.base import finding
from aegis.static.windows.model import MAX_STRINGS, ManifestReport

# XML varlık genişletme (XXE / milyar gülüş) saldırılarını ayrıştırmadan önce reddet
_DTD_PATTERN = re.compile(r"<!\s*(?:DOCTYPE|ENTITY)\b", re.IGNORECASE)

RUN_FULL_TRUST = "runFullTrust"

# ADR 0045 §4 — STATIC-WIN-012 geniş kısıtlı yetkiler
BROAD_RESTRICTED_CAPABILITIES = frozenset(
    {
        "broadFileSystemAccess",
        "allowElevation",
        "packageManagement",
        "unvirtualizedResources",
        "inputInjectionBrokered",
    }
)


def analyze_manifest(xml: bytes, rel_path: str) -> ManifestReport:
    """`AppxManifest.xml` baytlarını ayrıştırıp `ManifestReport` döndürür.

    `<!DOCTYPE` / `<!ENTITY` içeren ya da bozuk XML yükseltilmez, `skipped` listesine yazılır.
    """
    report = ManifestReport(rel_path=rel_path)

    probe = _decode_probe(xml)
    if _DTD_PATTERN.search(probe):
        report.skipped.append(f"{rel_path}: DOCTYPE/ENTITY içeren XML güvenlik nedeniyle reddedildi")
        return report

    try:
        root = ET.fromstring(xml)
    except (ET.ParseError, ValueError, TypeError) as exc:
        report.skipped.append(f"{rel_path}: XML ayrıştırma hatası: {exc}")
        return report

    seen_exes: set[str] = set()
    seen_protocols: set[str] = set()
    seen_file_types: set[str] = set()
    seen_caps: set[str] = set()
    seen_strings: set[str] = set()

    for el in root.iter():
        _collect_strings(el, report.strings, seen_strings)
        local = _local_name(el.tag)

        if local == "Identity" and report.identity is None:
            name = _attr(el, "Name")
            if name and name.strip():
                report.identity = name.strip()
        elif local == "Application":
            exe = _attr(el, "Executable")
            if exe and exe.strip():
                norm_exe = exe.strip().replace("\\", "/")
                if norm_exe not in seen_exes:
                    seen_exes.add(norm_exe)
                    report.executables.append(norm_exe)
        elif local == "Protocol":
            proto = _attr(el, "Name")
            if proto and proto.strip():
                norm_proto = proto.strip().lower()
                if norm_proto not in seen_protocols:
                    seen_protocols.add(norm_proto)
                    report.protocols.append(norm_proto)
        elif local == "FileType":
            raw_ft = (el.text or "").strip().lower()
            if raw_ft:
                ft = raw_ft if raw_ft.startswith(".") else f".{raw_ft}"
                if len(ft) > 1 and ft not in seen_file_types:
                    seen_file_types.add(ft)
                    report.file_types.append(ft)
        elif local == "Capability":
            cap = _attr(el, "Name")
            if cap and cap.strip():
                _check_capability(cap.strip(), rel_path, report, seen_caps)

    return report


def _decode_probe(xml: bytes) -> str:
    if xml.startswith((b"\xff\xfe", b"\xfe\xff")):
        return xml.decode("utf-16", errors="replace")
    return xml.decode("utf-8-sig", errors="replace")


def _local_name(tag: str) -> str:
    if "}" in tag:
        return tag.rsplit("}", 1)[1]
    return tag


def _attr(el: ET.Element, local: str) -> str | None:
    direct = el.get(local)
    if direct is not None:
        return direct
    for key, val in el.attrib.items():
        if _local_name(key) == local:
            return val
    return None


def _collect_strings(el: ET.Element, out: list[str], seen: set[str]) -> None:
    for val in el.attrib.values():
        text = val.strip()
        if text and text not in seen and len(out) < MAX_STRINGS:
            seen.add(text)
            out.append(text)
    if el.text:
        text = el.text.strip()
        if text and text not in seen and len(out) < MAX_STRINGS:
            seen.add(text)
            out.append(text)
    if el.tail:
        text = el.tail.strip()
        if text and text not in seen and len(out) < MAX_STRINGS:
            seen.add(text)
            out.append(text)


def _check_capability(
    cap: str,
    rel_path: str,
    report: ManifestReport,
    seen_caps: set[str],
) -> None:
    if cap in seen_caps:
        return
    if cap == RUN_FULL_TRUST:
        seen_caps.add(cap)
        report.findings.append(
            finding(
                "STATIC-WIN-011",
                "Tam güven yetkisi (runFullTrust) isteniyor",
                "MSIX paketi runFullTrust kısıtlı yetkisini istiyor: uygulama AppContainer "
                "yalıtımı dışında tam kullanıcı yetkisiyle çalışır. Gerçekten gerekmiyorsa kaldırın.",
                StaticLocation(file=rel_path, element=f"Capability {cap}"),
                cwe="CWE-250",
            )
        )
    elif cap in BROAD_RESTRICTED_CAPABILITIES:
        seen_caps.add(cap)
        report.findings.append(
            finding(
                "STATIC-WIN-012",
                f"Geniş kısıtlı MSIX yetkisi: {cap}",
                f"MSIX paketi '{cap}' geniş kısıtlı yetkisini istiyor. Bu yetki saldırı "
                "yüzeyini ve olası bir istismarın etkisini genişletir; yalnızca zorunluysa kullanın.",
                StaticLocation(file=rel_path, element=f"Capability {cap}"),
                cwe="CWE-250",
            )
        )
