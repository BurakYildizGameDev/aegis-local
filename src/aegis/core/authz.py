"""Yetkilendirme testi sözleşme modelleri — TDD-1 §14.5, ADR 0008.

`AuthzCheck` bir uç noktanın sonucudur ve `authz_check` olayının verisidir: A (kaydın sahibi), B (başka
kullanıcı) ve kimliksiz yanıtların maskelenmiş özeti ile karar. Bulguyu oracle bundan üretir.
"""

from __future__ import annotations

from collections.abc import Callable
from enum import StrEnum
from typing import Any, Literal, Protocol

from pydantic import Field

from aegis.core.models import ContractModel

USER_B_TRIGGER: Literal["authz_user_b"] = "authz_user_b"  # B kullanıcısıyla giriş yapan setup flow


class AuthzIdentity(StrEnum):
    USER_A = "user_a"
    USER_B = "user_b"
    ANONYMOUS = "anonymous"


class AuthzVerdict(StrEnum):
    IDOR_CONFIRMED = "idor_confirmed"  # B'nin yanıtında A'nın canary'si var
    IDOR_LIKELY = "idor_likely"  # B, A ile (neredeyse) aynı veriyi aldı
    NO_AUTH = "no_auth"  # aynı veri kimliksiz de alındı
    PROTECTED = "protected"
    INCONCLUSIVE = "inconclusive"

    @property
    def failed(self) -> bool:
        return self in {AuthzVerdict.IDOR_CONFIRMED, AuthzVerdict.IDOR_LIKELY, AuthzVerdict.NO_AUTH}


class AuthzAnswer(ContractModel):
    status: int | None = None  # None → yanıt alınamadı (bkz. error)
    error: str | None = None
    body_size: int = 0
    similarity: float | None = None  # A'nın yanıtına benzerlik (0–1); karşılaştırılamadıysa None
    canary: bool = False  # A'nın yanıtındaki canary burada da var
    excerpt: str | None = None  # maskeli, en fazla 4 KB


class AuthzCheck(ContractModel):
    method: str
    scheme: str
    host: str
    port: int
    path_template: str
    path: str  # kararın dayandığı istek (maskeli)
    resource: bool  # istek belirli bir kaydı gösteriyor (kimlik yolda, sorguda ya da gövdede)
    verdict: AuthzVerdict
    reason: str
    source_flow_id: str
    answers: dict[AuthzIdentity, AuthzAnswer] = Field(default_factory=dict)
    examples: int = 1  # denenen örnek istek


class AuthzOutcome(ContractModel):
    checks: tuple[AuthzCheck, ...] = ()
    summary: dict[str, Any] = Field(default_factory=dict)


class AuthzRunner(Protocol):
    """Motorun yetkilendirme testine bakışı: `network.authz.AuthzTester` yapısal olarak karşılar (K9)."""

    def freeze_user_a(self) -> None:
        """A'nın oturumunu ve isteklerini sabitler."""
        ...

    def start_user_b(self) -> None:
        """Uygulama verisi silindi, B giriş yapmak üzere: bundan sonra yakalanan kimlik B'nindir."""
        ...

    def drop_user_b(self) -> None:
        """Giriş tamamlanmadı: yakalanan kimliğin B'nin olduğu bilinmiyor, kullanılmaz."""
        ...

    def user_b_ready(self) -> bool:
        """B'nin A'dan farklı bir kimliği yakalandı mı (ya da kapsam dosyasında verildi mi)?"""
        ...

    def run(self, should_stop: Callable[[], bool]) -> AuthzOutcome:
        """İstekleri gönderir. Kapsam dışı bir istekte `ScopeViolation` fırlatır: koşu durur."""
        ...
