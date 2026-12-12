"""İmza kuralları — TDD-2 §8.2 `STATIC-AND-SIG-001`, `-002` ve `STATIC-AND-NATIVE-001`."""

from __future__ import annotations

from dataclasses import dataclass

from aegis.core.hints import StaticFinding, StaticLocation
from aegis.static.base import finding

DEBUG_SUBJECT = "Android Debug"  # konu adındaki ortak ad (CN); biçim kütüphaneye göre değişir


@dataclass(frozen=True)
class SignatureInfo:
    v1: bool
    v2: bool
    v3: bool
    subjects: tuple[str, ...]  # "CN=Android Debug, O=Android, C=US"

    @property
    def debug_signed(self) -> bool:
        return any(DEBUG_SUBJECT in s for s in self.subjects)


def evaluate(sig: SignatureInfo, debuggable: bool, min_sdk: int | None) -> list[StaticFinding]:
    out: list[StaticFinding] = []
    loc = StaticLocation(
        file="META-INF",
        element="signature",
        excerpt=f"v1={sig.v1} v2={sig.v2} v3={sig.v3}; {'; '.join(sig.subjects)}",
    )
    if sig.v1 and not (sig.v2 or sig.v3):
        weak = " minSdk < 24 cihazlarda" if min_sdk is not None and min_sdk < 24 else ""
        out.append(
            finding(
                "STATIC-AND-SIG-001",
                "Yalnızca v1 (JAR) imzası",
                f"APK yalnızca v1 şemasıyla imzalı{weak}: v1 imzası ZIP meta verisini korumaz (Janus, "
                "CVE-2017-13156 sınıfı). v2/v3 imzası ekleyin.",
                loc,
                key="v1-only",
                cwe="CWE-347",
                masvs="MASVS-RESILIENCE-2",
            )
        )
    if sig.debug_signed and not debuggable:
        out.append(
            finding(
                "STATIC-AND-SIG-002",
                "Release paketi debug sertifikasıyla imzalı",
                'Paket debuggable değil (release) ama "Android Debug" sertifikasıyla imzalı: bu anahtar '
                "herkesin SDK'sında var; güncelleme zinciri ve imza tabanlı izinler korunmaz.",
                loc,
                key="debug-cert",
                cwe="CWE-321",
                masvs="MASVS-RESILIENCE-2",
            )
        )
    return out


def native_libraries(files: list[str]) -> StaticFinding | None:
    libs: dict[str, set[str]] = {}
    for name in files:
        parts = name.split("/")
        if len(parts) == 3 and parts[0] == "lib" and parts[2].endswith(".so"):
            libs.setdefault(parts[2], set()).add(parts[1])
    if not libs:
        return None
    abis = sorted({a for v in libs.values() for a in v})
    listing = ", ".join(f"{lib} ({'/'.join(sorted(a))})" for lib, a in sorted(libs.items()))
    return finding(
        "STATIC-AND-NATIVE-001",
        f"{len(libs)} native kütüphane ({', '.join(abis)})",
        f"Bilgi: native kod bellek güvenliği hatalarına açıktır ve DEX analizinin dışındadır: {listing}",
        StaticLocation(file="lib/", element="native", excerpt=listing[:300]),
        key="native",
    )
