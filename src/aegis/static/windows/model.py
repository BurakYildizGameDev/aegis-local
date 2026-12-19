"""Windows statik analizinin ortak türleri ve sınırları — ADR 0045.

Her biçim modülü (`pe`, `dotnet`, `msix`, `electron`, `msi`) bayt girdisi alır ve aşağıdaki raporlardan birini
döndürür; dosya sistemi ve yönlendirme `analyzer.py`'dedir. Modüller birbirini çağırmaz (yalnız `strings`).
Raporlarda bulgu adayları `aegis.static.base.finding(...)` ile üretilir; şiddet taşımaz (ADR 0006).
"""

from __future__ import annotations

from dataclasses import dataclass, field

from aegis.static.base import StaticFinding

# Girdi uzantıları burada: CLI platform seçimi biçim kütüphanelerini (--extra windows) yüklemeden kullanır.
PE_SUFFIXES = frozenset({".exe", ".dll"})
PACKAGE_SUFFIXES = frozenset({".msix", ".appx", ".msixbundle", ".appxbundle"})
SUPPORTED_SUFFIXES = PE_SUFFIXES | PACKAGE_SUFFIXES | {".msi"}

# ---- sınırlar (ADR 0045 §5, §7)
MAX_PE_BYTES = 512 * 1024 * 1024
MAX_OWN_BINARIES = 2000
MAX_STRING_SCAN_BYTES = 64 * 1024 * 1024
MAX_STRINGS = 200_000
MIN_STRING_LEN = 6
MAX_NESTED_DEPTH = 2
MAX_BUNDLE_ENTRY_BYTES = 256 * 1024 * 1024
MAX_CAB_TOTAL_BYTES = 2 * 1024**3
MAX_CAB_MEMBERS = 20_000


@dataclass(frozen=True)
class ExtractedFile:
    """Bir paketin içinden bellekte çıkarılmış dosya (`rel_path` iç içe için `paket.msi!/klasör/ad.dll`)."""

    rel_path: str
    data: bytes


@dataclass
class PeReport:
    """`pe.analyze_pe` sonucu."""

    rel_path: str
    machine: str = ""  # "x86", "x64", "arm64", "arm64ec", "arm"
    is_dll: bool = False
    is_dotnet: bool = False  # CLR başlığı var
    il_only: bool = False  # COMIMAGE_FLAGS_ILONLY
    is_apphost: bool = False  # .NET başlatıcısı (ADR 0045 §3); analyzer kardeş .dll'e bakarak kesinleştirir
    company: str | None = None  # sürüm kaynağı CompanyName
    signed: bool = False
    has_bundle: bool = False  # .NET tek dosya paketi imzası bulundu
    findings: list[StaticFinding] = field(default_factory=list)
    strings: list[str] = field(default_factory=list)  # ASCII + UTF-16LE, sırayla, tekrarsız
    skipped: list[str] = field(default_factory=list)  # "<yol>: neden"


@dataclass
class DotnetReport:
    """`dotnet.analyze_dotnet` sonucu."""

    rel_path: str
    assembly_name: str | None = None
    findings: list[StaticFinding] = field(default_factory=list)
    user_strings: list[str] = field(default_factory=list)  # #US yığını, sırayla, tekrarsız
    bundle_entries: list[ExtractedFile] = field(default_factory=list)  # tek dosya paketinin içi
    skipped: list[str] = field(default_factory=list)


@dataclass
class ManifestReport:
    """`msix.analyze_manifest` sonucu (AppxManifest.xml)."""

    rel_path: str
    identity: str | None = None  # Identity Name
    executables: list[str] = field(default_factory=list)  # Application Executable (paket içi göreli)
    protocols: list[str] = field(default_factory=list)  # şema adları, küçük harf
    file_types: list[str] = field(default_factory=list)  # ".aegisnote" gibi, küçük harf
    findings: list[StaticFinding] = field(default_factory=list)
    strings: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)


@dataclass
class ElectronReport:
    """`electron.analyze_asar` sonucu."""

    rel_path: str
    findings: list[StaticFinding] = field(default_factory=list)
    scripts: list[tuple[str, str]] = field(default_factory=list)  # (asar içi yol, metin) — sır taraması için
    skipped: list[str] = field(default_factory=list)


@dataclass
class MsiReport:
    """`msi.analyze_msi` sonucu."""

    rel_path: str
    product_name: str | None = None
    product_version: str | None = None
    manufacturer: str | None = None
    properties: dict[str, str] = field(default_factory=dict)
    custom_actions: list[tuple[str, int, str, str]] = field(default_factory=list)  # (ad, tür, kaynak, hedef)
    files: list[ExtractedFile] = field(default_factory=list)  # CAB'lardan çıkan dosyalar (gerçek adlarıyla)
    findings: list[StaticFinding] = field(default_factory=list)
    strings: list[str] = field(default_factory=list)  # tablo metinleri (sır taraması için)
    skipped: list[str] = field(default_factory=list)
