"""Bulgu bastırma (`suppressions.yaml`) — TDD-1 §20 R4, ADR 0035.

    version: 1
    suppressions:
      - rule: STATIC-AND-011            # joker olabilir: STATIC-AND-CODE-*
        match: "com.x.DebugActivity"    # isteğe bağlı: başlıkta ya da açıklamada geçen metin
        reason: "Hedef SDK yükseltmesi 2027-Q1'de planlandı."
        expires: 2027-03-31             # isteğe bağlı: bu günden sonra geçersiz
      - fingerprint: 3f2a…              # yalnızca bu bulgu
        reason: "..."

Bastırılan bulgu silinmez: raporda gerekçesiyle ayrı bölümdedir; şiddet dağılımına ve çıkış koduna katılmaz.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Sequence
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Literal, Self

import yaml
from pydantic import Field, ValidationError, field_validator, model_validator

from aegis.core.errors import ConfigError
from aegis.core.findings import Finding
from aegis.core.models import ContractModel


class Suppression(ContractModel):
    rule: str | None = None
    fingerprint: str | None = None
    match: str | None = None
    reason: str = Field(min_length=1)
    expires: dt.date | None = None

    @field_validator("reason")
    @classmethod
    def _reason(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("gerekçe boş olamaz")
        return v.strip()

    @model_validator(mode="after")
    def _target(self) -> Self:
        if (self.rule is None) == (self.fingerprint is None):
            raise ValueError("rule ya da fingerprint'ten tam olarak biri verilmeli")
        if self.rule is not None and not self.rule.strip("*? "):
            raise ValueError("bütün kuralları bastıran desen kullanılamaz")
        if self.fingerprint is not None and len(self.fingerprint) < 8:
            raise ValueError("parmak izi en az 8 karakter olmalı")
        return self

    def covers(self, finding: Finding) -> bool:
        if self.fingerprint is not None:
            # Birleşmiş bulgunun yalnızca ana parmak izi sayılır: öteki hatayı da gizlemesin.
            return finding.fingerprint == self.fingerprint and self._matches(finding)
        return fnmatchcase(finding.rule_id, self.rule or "") and self._matches(finding)

    def _matches(self, finding: Finding) -> bool:
        return self.match is None or self.match in finding.title or self.match in finding.description

    def expired(self, today: dt.date) -> bool:
        return self.expires is not None and today > self.expires

    @property
    def label(self) -> str:
        target = self.rule or f"parmak izi {self.fingerprint}"
        return f"{target} ({self.match})" if self.match else target


class SuppressionFile(ContractModel):
    version: Literal[1] = 1
    suppressions: tuple[Suppression, ...] = ()


class SuppressedFinding(ContractModel):
    finding: Finding
    reason: str
    expires: dt.date | None = None


def load_suppressions(path: Path) -> SuppressionFile:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ConfigError(f"bastırma dosyası bulunamadı: {path}") from exc
    except (OSError, yaml.YAMLError) as exc:
        raise ConfigError(f"{path}: okunamadı: {exc}") from exc
    try:
        return SuppressionFile.model_validate(data or {})
    except ValidationError as exc:
        details = "; ".join(f"{'.'.join(map(str, e['loc'])) or '<kök>'}: {e['msg']}" for e in exc.errors())
        raise ConfigError(f"{path}: geçersiz bastırma dosyası: {details}") from exc


def split(
    findings: Sequence[Finding], rules: SuppressionFile, today: dt.date
) -> tuple[list[Finding], list[SuppressedFinding], list[Suppression]]:
    """(açık bulgular, bastırılanlar, süresi dolduğu için uygulanmayan ama eşleşen kurallar)"""
    active = [s for s in rules.suppressions if not s.expired(today)]
    expired = [s for s in rules.suppressions if s.expired(today)]
    open_: list[Finding] = []
    hidden: list[SuppressedFinding] = []
    stale: list[Suppression] = []
    for finding in findings:
        rule = next((s for s in active if s.covers(finding)), None)
        if rule is not None:
            hidden.append(SuppressedFinding(finding=finding, reason=rule.reason, expires=rule.expires))
            continue
        open_.append(finding)
        stale += [s for s in expired if s.covers(finding) and s not in stale]
    return open_, hidden, stale
