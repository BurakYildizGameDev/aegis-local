"""Statik analizden dinamik fazlara aktarılan ipuçları — TDD-2 §8.3, TDD-1 §13.1.

v2.1 (ADR 0015): Bu modeller `core`'dadır; statik analizör (`static/`) üretir, motor (`engine/`,
COMPONENTS fazı) tüketir. `engine → static` bağımlılığı yasak olduğu için ortak yer core'dur.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field

from aegis.core.models import ContractModel


class IntentFilterHint(ContractModel):
    actions: tuple[str, ...] = ()
    categories: tuple[str, ...] = ()
    schemes: tuple[str, ...] = ()
    hosts: tuple[str, ...] = ()
    paths: tuple[str, ...] = ()  # path, pathPrefix, pathPattern birleşik gösterim
    mime_types: tuple[str, ...] = ()


class ComponentHint(ContractModel):
    kind: Literal["activity", "service", "receiver", "provider"]
    name: str  # tam sınıf adı
    exported: bool | None  # None = belirsiz
    permission_protected: bool
    intent_filters: tuple[IntentFilterHint, ...] = ()
    authorities: tuple[str, ...] = ()  # provider
    extra_keys: tuple[str, ...] = ()  # (full derinlik) getStringExtra("x") gibi sabit anahtarlar


class DynamicHints(ContractModel):
    exported_components: tuple[ComponentHint, ...] = ()  # Android
    deep_link_patterns: tuple[str, ...] = ()  # "notes://open/{id}", "https://x.com/app/*"
    declared_screens: tuple[str, ...] = ()
    network_security: dict[str, Any] = Field(default_factory=dict)  # cleartext domainler, kullanıcı CA güveni
    candidate_hosts: tuple[str, ...] = ()  # koddaki URL'lerden çıkarılan hostlar
    urls_in_code: tuple[str, ...] = ()
