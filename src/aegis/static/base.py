"""Statik analiz tabanı — TDD-1 §13.1, TDD-2 §8.1.

`StaticResult`/`StaticFinding`/`StaticLocation` core'dadır (motor `static`'e bağımlı olamaz, ADR 0025);
burada yeniden dışa aktarılır. Kurallar `finding(...)` ile aday üretir: şiddet TAŞIMAZ (ADR 0006).
"""

from __future__ import annotations

import zipfile
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import ClassVar

from aegis.core.config import StaticSection
from aegis.core.errors import AegisError
from aegis.core.findings import Confidence, FindingCandidate, FindingCategory
from aegis.core.hints import (
    ComponentHint,
    DynamicHints,
    IntentFilterHint,
    StaticFinding,
    StaticLocation,
    StaticResult,
)
from aegis.core.models import Platform

__all__ = [
    "ComponentHint",
    "DynamicHints",
    "IntentFilterHint",
    "StaticAnalyzer",
    "StaticContext",
    "StaticFinding",
    "StaticLocation",
    "StaticResult",
    "UnsafeArchive",
    "check_archive",
    "check_zip_infos",
    "finding",
]

MAX_MEMBERS = 20_000
MAX_TOTAL_BYTES = 2 * 1024**3


class UnsafeArchive(AegisError):
    """ZIP güvenli değil: çok fazla üye, sıkıştırma bombası ya da yol geçişi (zip-slip)."""


@dataclass(frozen=True)
class StaticContext:
    config: StaticSection = field(default_factory=StaticSection)
    secret_patterns: Path | None = None  # None → paketle gelen payloads/secret_patterns.yaml


class StaticAnalyzer(ABC):
    platform: ClassVar[Platform]

    @abstractmethod
    def analyze(self, artifact: Path, ctx: StaticContext) -> StaticResult: ...


def check_archive(path: Path, max_members: int = MAX_MEMBERS, max_total: int = MAX_TOTAL_BYTES) -> int:
    """Açmadan önce merkezi dizini denetler; toplam açılmış boyutu döndürür. Üyeler diske yazılmaz
    (androguard bellekten okur), yine de kötü niyetli bir arşiv burada reddedilir."""
    try:
        with zipfile.ZipFile(path) as archive:
            infos = archive.infolist()
    except (zipfile.BadZipFile, OSError) as exc:
        raise UnsafeArchive(f"{path.name}: ZIP okunamadı: {exc}") from exc
    return check_zip_infos(infos, path.name, max_members, max_total)


def check_zip_infos(
    infos: list[zipfile.ZipInfo], name: str, max_members: int = MAX_MEMBERS, max_total: int = MAX_TOTAL_BYTES
) -> int:
    """`check_archive` denetiminin kendisi; bellekte açılan iç içe paketler için de kullanılır (ADR 0045)."""
    if len(infos) > max_members:
        raise UnsafeArchive(f"{name}: {len(infos)} üye (sınır {max_members})")
    total = 0
    for info in infos:
        member = info.filename.replace("\\", "/")
        parts = PurePosixPath(member).parts
        if member.startswith("/") or ".." in parts or (parts and parts[0].endswith(":")):
            raise UnsafeArchive(f"{name}: yol geçişi içeren üye: {info.filename!r}")
        total += info.file_size
        if total > max_total:
            raise UnsafeArchive(f"{name}: açılmış boyut {max_total // 1024**2} MB sınırını aşıyor")
    return total


def finding(
    rule_id: str,
    title: str,
    description: str,
    location: StaticLocation,
    *,
    confidence: Confidence = Confidence.CONFIRMED,
    category: FindingCategory = FindingCategory.STATIC_SECURITY,
    key: str | None = None,
    cwe: str | None = None,
    masvs: str | None = None,
) -> StaticFinding:
    """Statik aday. Parmak izi anahtarı varsayılan olarak konumdur (dosya + öğe): aynı kural aynı yerde
    bir kez raporlanır."""
    return StaticFinding(
        candidate=FindingCandidate(
            rule_id=rule_id,
            title=title,
            category=category,
            confidence=confidence,
            fingerprint_key=key if key is not None else f"{location.file}|{location.element}",
            description=description,
            related_seqs=(),
            cwe=cwe,
            masvs=masvs,
        ),
        location=location,
    )
