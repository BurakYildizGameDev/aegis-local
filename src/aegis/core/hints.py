"""Statik analizden dinamik fazlara aktarılan ipuçları — TDD-2 §8.3, TDD-1 §13.1.

v2.1 (ADR 0015): Bu modeller `core`'dadır; statik analizör (`static/`) üretir, motor (`engine/`,
COMPONENTS fazı) tüketir. `engine → static` bağımlılığı yasak olduğu için ortak yer core'dur.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field

from aegis.core.findings import FindingCandidate
from aegis.core.models import AppInfo, ContractModel

VIEW = "android.intent.action.VIEW"
BROWSABLE = "android.intent.category.BROWSABLE"
LAUNCHER = "android.intent.category.LAUNCHER"


class IntentFilterHint(ContractModel):
    actions: tuple[str, ...] = ()
    categories: tuple[str, ...] = ()
    schemes: tuple[str, ...] = ()
    hosts: tuple[str, ...] = ()
    paths: tuple[str, ...] = ()  # path, pathPrefix, pathPattern birleşik gösterim
    mime_types: tuple[str, ...] = ()

    @property
    def opens_links(self) -> bool:
        return VIEW in self.actions and BROWSABLE in self.categories

    @property
    def is_launcher(self) -> bool:
        return LAUNCHER in self.categories


class ComponentHint(ContractModel):
    kind: Literal["activity", "service", "receiver", "provider"]
    name: str  # tam sınıf adı
    exported: bool | None  # None = belirsiz
    permission_protected: bool
    intent_filters: tuple[IntentFilterHint, ...] = ()
    authorities: tuple[str, ...] = ()  # provider
    provider_paths: tuple[str, ...] = ()  # (full derinlik) UriMatcher.addURI yolları: "notes", "notes/#"
    extra_keys: tuple[str, ...] = ()  # (full derinlik) getStringExtra("x") gibi sabit anahtarlar


class InputConstant(ContractModel):
    """(A16) Uygulamanın kodunda geçen, kullanıcı girdisi olarak denenmeye değer sabit (ADR 0034)."""

    value: str
    source: Literal["dex", "native", "dotnet"]  # dex, dotnet (W9: IL): karşılaştırmada kullanıldığı kesin
    where: str = ""  # metot ya da kütüphane yolu


class DynamicHints(ContractModel):
    exported_components: tuple[ComponentHint, ...] = ()  # Android
    deep_link_patterns: tuple[str, ...] = ()  # "notes://open/{id}", "https://x.com/app/*"
    declared_screens: tuple[str, ...] = ()
    network_security: dict[str, Any] = Field(default_factory=dict)  # cleartext domainler, kullanıcı CA güveni
    candidate_hosts: tuple[str, ...] = ()  # koddaki URL'lerden çıkarılan hostlar
    urls_in_code: tuple[str, ...] = ()
    input_constants: tuple[InputConstant, ...] = ()  # (A16) fuzz sözlüğü; sır kalıbına uyanlar yoktur
    file_types: tuple[str, ...] = ()  # (W7, ADR 0045) MSIX dosya ilişkilendirmeleri: ".aegisnote"
    # (W8, ADR 0046) Windows ikililerinin dizgelerinden komut satırı bayrakları: "--logout", "/safe"
    cli_flags: tuple[str, ...] = ()
    # (W9, ADR 0047) Statik olarak tanınan arayüz çatıları: "electron", "cef", "webview2", "wpf", "winforms",
    # "qt", "javafx", "swing", "flutter", "avalonia", "winui", "win32". Kesin değildir; rapora ve
    # Chromium erişilebilirlik kararına girer.
    ui_frameworks: tuple[str, ...] = ()


class StaticLocation(ContractModel):
    """(A11) Statik bulgunun konumu: dosya (`AndroidManifest.xml`, `res/xml/nsc.xml`, `classes.dex`) ve
    içindeki öğe (`activity com.x.DebugActivity`, `Lcom/x/Net;->trust`). APK'da kaynak satırı yoktur."""

    file: str
    element: str = ""
    excerpt: str = ""  # kısa alıntı (manifest öğesi, sır için maskeli değer)


class StaticFinding(ContractModel):
    candidate: FindingCandidate
    location: StaticLocation


class StaticResult(ContractModel):
    """Statik analizin çıktısı (TDD-1 §13.1). `static/` üretir; motor (STATIC fazı) ve `aegis static` tüketir.
    Motor `static`'e bağımlı olamadığı için (K9) model core'dadır (ADR 0025)."""

    app: AppInfo
    findings: tuple[StaticFinding, ...] = ()
    hints: DynamicHints = Field(default_factory=DynamicHints)
    depth: Literal["manifest", "full"] = "manifest"
    complete: bool = True  # False: zaman sınırı aşıldı ya da bir adım başarısız (kısmi sonuç)
    limitations: tuple[str, ...] = ()
    stats: dict[str, Any] = Field(default_factory=dict)  # süreler (sn), sayaçlar
