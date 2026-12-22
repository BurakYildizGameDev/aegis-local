"""Ortak sır tarayıcı — TDD-1 §13.5.

Kaynaklar (`SecretSource`: dosya + öğe + metin) desenlerle taranır. Yanlış pozitifi azaltmak için:
Shannon entropisi eşiği (desene göre), bilinen örnek/placeholder değerler, test dizinleri ve aynı değerin
çok sayıda yerde geçmesi (kütüphane sabiti). Rapora değerin tamamı YAZILMAZ: ilk 4 + son 4 karakter,
uzunluk ve sha256 kısaltması (`mask`).
"""

from __future__ import annotations

import hashlib
import math
import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import yaml
from pydantic import Field, ValidationError

from aegis.core.errors import ConfigError
from aegis.core.findings import Confidence, FindingCategory
from aegis.core.models import ContractModel
from aegis.static.base import StaticFinding, StaticLocation, finding

_TEST_DIRS = re.compile(r"(^|/)(test|tests|androidTest|testdata|__tests__)(/|$)", re.IGNORECASE)
_CODE_FILES = re.compile(r"\.(?:m?js|cjs|jsx|ts|tsx)$", re.IGNORECASE)
_QUOTES = frozenset("\"'`")


def _is_code(source: SecretSource) -> bool:
    return source.element == "script" or bool(_CODE_FILES.search(source.file))


class SecretPattern(ContractModel):
    id: str = Field(pattern=r"^[A-Z0-9][A-Z0-9-]*$")
    title: str
    regex: str
    group: int = 0
    confidence: Literal["possible", "likely", "confirmed"] = "possible"
    min_entropy: float | None = None
    # (W9) Betik kodunda (JS) değer yalnız dizge sabitiyse sayılır: küçültülmüş pakette `accessToken=Cd.E…`
    # bir ifadedir, gizli değer değil. Yapılandırma dosyalarında tırnaksız değer doğaldır.
    quoted_in_code: bool = False
    note: str | None = None


class SecretPatternFile(ContractModel):
    schema_version: Literal[1] = 1
    placeholders: tuple[str, ...] = ()
    library_repeat_threshold: int = Field(default=20, ge=2)
    patterns: tuple[SecretPattern, ...]


@dataclass(frozen=True)
class SecretSource:
    file: str  # APK içi yol: "res/values/strings.xml", "assets/config.json", "classes.dex"
    element: str  # "string aws_key", "Lcom/x/Api;->init" ...
    text: str


@dataclass
class SecretHit:
    pattern: SecretPattern
    value: str
    sources: list[SecretSource]


def default_patterns_path() -> Path:
    from aegis.core.config import default_config_dir

    packaged = default_config_dir().parent / "payloads" / "secret_patterns.yaml"
    if packaged.is_file():
        return packaged
    return Path(__file__).resolve().parents[3] / "payloads" / "secret_patterns.yaml"


def load_patterns(path: Path | None = None) -> SecretPatternFile:
    path = path or default_patterns_path()
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        parsed = SecretPatternFile.model_validate(raw)
    except (OSError, yaml.YAMLError) as exc:
        raise ConfigError(f"{path}: sır desenleri okunamadı: {exc}") from exc
    except ValidationError as exc:
        raise ConfigError(f"{path}: geçersiz sır deseni dosyası: {exc.errors()[0]['msg']}") from exc
    for pattern in parsed.patterns:
        try:
            compiled = re.compile(pattern.regex)
        except re.error as exc:
            raise ConfigError(f"{path}: {pattern.id}: geçersiz regex: {exc}") from exc
        if pattern.group > compiled.groups:
            raise ConfigError(f"{path}: {pattern.id}: grup {pattern.group} yok")
    return parsed


def shannon_entropy(value: str) -> float:
    """Karakter başına bit. Boş dize → 0."""
    if not value:
        return 0.0
    counts = Counter(value)
    n = len(value)
    return -sum(c / n * math.log2(c / n) for c in counts.values())


def mask(value: str) -> str:
    """Rapora yazılan gösterim: `AKIA…8XRT (20 karakter, sha256:1a2b3c4d5e6f)`."""
    digest = hashlib.sha256(value.encode("utf-8")).hexdigest()[:12]
    shown = f"{value[:4]}…{value[-4:]}" if len(value) > 12 else "…"
    return f"{shown} ({len(value)} karakter, sha256:{digest})"


class SecretScanner:
    def __init__(self, patterns: SecretPatternFile) -> None:
        self.file = patterns
        self._compiled = [(p, re.compile(p.regex)) for p in patterns.patterns]
        self._placeholders = tuple(x.lower() for x in patterns.placeholders)
        self.skipped: Counter[str] = Counter()  # neden → sayı (rapor sınırlamaları için)

    def hits(self, sources: Iterable[SecretSource]) -> list[SecretHit]:
        found: dict[tuple[str, str], SecretHit] = {}
        for source in sources:
            if _TEST_DIRS.search(source.file):
                continue
            for pattern, regex in self._compiled:
                code = pattern.quoted_in_code and _is_code(source)
                for match in regex.finditer(source.text):
                    value = match.group(pattern.group)
                    if code:
                        start = match.start(pattern.group)
                        if start == 0 or source.text[start - 1] not in _QUOTES:
                            self.skipped["code_expression"] += 1
                            continue
                    if not self._plausible(pattern, value):
                        continue
                    hit = found.setdefault((pattern.id, value), SecretHit(pattern, value, []))
                    hit.sources.append(source)
        out = []
        for hit in found.values():
            if len(hit.sources) >= self.file.library_repeat_threshold:
                self.skipped["library_repeat"] += 1
                continue
            out.append(hit)
        return sorted(out, key=lambda h: (h.pattern.id, h.sources[0].file, h.sources[0].element, h.value))

    def scan(self, sources: Iterable[SecretSource]) -> list[StaticFinding]:
        return [_to_finding(hit) for hit in self.hits(sources)]

    def _plausible(self, pattern: SecretPattern, value: str) -> bool:
        lowered = value.lower()
        if any(p in lowered for p in self._placeholders):
            self.skipped["placeholder"] += 1
            return False
        if pattern.min_entropy is not None and shannon_entropy(value) < pattern.min_entropy:
            self.skipped["low_entropy"] += 1
            return False
        return True


def _to_finding(hit: SecretHit) -> StaticFinding:
    first = hit.sources[0]
    places = sorted({f"{s.file} ({s.element})" if s.element else s.file for s in hit.sources})
    more = (
        f" Toplam {len(places)} yerde: {', '.join(places[:5])}{' …' if len(places) > 5 else ''}."
        if len(places) > 1
        else ""
    )
    shown = mask(hit.value)
    description = f"{hit.pattern.title} uygulama paketine gömülü: {shown}, konum {places[0]}.{more}"
    if hit.pattern.note:
        description += f" {hit.pattern.note}"
    return finding(
        f"STATIC-SECRET-{hit.pattern.id}",
        f"{hit.pattern.title}: {first.file}",
        description,
        StaticLocation(file=first.file, element=first.element, excerpt=shown),
        confidence=Confidence(hit.pattern.confidence),
        category=FindingCategory.STATIC_SECURITY,
        key=hashlib.sha256(hit.value.encode("utf-8")).hexdigest()[:32],  # aynı sır = aynı bulgu
        cwe="CWE-798",
        masvs="MASVS-CRYPTO-2",
    )
