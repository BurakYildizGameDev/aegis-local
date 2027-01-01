"""Bulgu ve kanıt modelleri — TDD-2 §5 "Bulgu ve Kanıt Modelleri".

v2.1 (ADR 0015): `FindingCandidate` burada tanımlıdır, çünkü onu hem oracle'lar hem statik
analizör üretir; `static → oracles` bağımlılığı yasaktır.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from pydantic import Field

from aegis.core.models import ContractModel


class Severity(StrEnum):
    CRITICAL = "critical"
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"
    INFO = "info"


class Confidence(StrEnum):
    CONFIRMED = "confirmed"  # kanıt kesin (çökme stack trace'i, canary başka kullanıcıda görüldü)
    LIKELY = "likely"  # güçlü belirti (sunucu 500 + SQL hata mesajı)
    POSSIBLE = "possible"  # sezgisel (bellek trendi, regex ile bulunan sır)


class FindingCategory(StrEnum):
    STABILITY = "stability"  # çökme, ANR
    PERFORMANCE = "performance"  # bellek sızıntısı, CPU kilitlenmesi
    STATIC_SECURITY = "static_security"
    DYNAMIC_SECURITY = "dynamic_security"
    PRIVACY = "privacy"  # log'a/diske hassas veri sızıntısı
    NETWORK = "network"  # cleartext, istemci dayanıksızlığı, çift istek
    AUTHZ = "authz"  # IDOR, eksik kimlik doğrulama


class EvidenceKind(StrEnum):
    SCREENSHOT = "screenshot"
    UI_TREE = "ui_tree"
    LOG_EXCERPT = "log_excerpt"
    STACKTRACE = "stacktrace"
    NETWORK_FLOW = "network_flow"
    FILE_EXCERPT = "file_excerpt"
    TELEMETRY_SERIES = "telemetry_series"
    STATIC_LOCATION = "static_location"


class EvidenceRef(ContractModel):
    evidence_id: str  # "E000042"
    kind: EvidenceKind
    path: str  # koşu dizinine GÖRELİ yol
    sha256: str
    captured_at: float
    caption: str = ""


class ReproInfo(ContractModel):
    master_seed: int
    action_ids: tuple[str, ...]  # bulguya giden aksiyon zinciri (minimize edilmişse kısa)
    minimized: bool = False
    replay_command: str  # "aegis replay reports/x --until F-0003"
    preconditions: tuple[str, ...] = ()  # "setup_flow:login_user_a" vb.


class MergedRule(ContractModel):
    """(A12, ADR 0027) Aynı kök nedenin başka bir yoldan (başka kuralla) görülmesi."""

    rule_id: str
    fingerprint: str
    origin: str | None = None


class Finding(ContractModel):
    finding_id: str  # "F-0001" — koşu içinde sıralı, rapor sırası
    fingerprint: str  # tekilleştirme anahtarı (core/fingerprint.py)
    rule_id: str  # "STAB-CRASH-001", "NET-DUP-001", "STATIC-AND-012"
    title: str
    category: FindingCategory
    severity: Severity
    confidence: Confidence
    description: str
    first_seen_seq: int  # events.jsonl sıra numarası
    occurrences: int = 1
    related_action_ids: tuple[str, ...] = ()
    repro: ReproInfo | None = None  # statik bulgularda None
    evidence: tuple[EvidenceRef, ...] = ()
    cwe: str | None = None  # "CWE-639"
    masvs: str | None = None  # "MASVS-NETWORK-1"
    maswe: str | None = None  # "MASWE-0026"; rapor kurulurken eklenir (core/maswe.py)
    remediation: str | None = None
    llm_notes: str | None = None  # opsiyonel LLM yorumu; ASLA şiddet/doğruluk belirlemez
    # (A12) Hatanın görüldüğü yollar: "ui" | "component" | "deep_link"; bilinmiyorsa boş.
    origins: tuple[str, ...] = ()
    merged: tuple[MergedRule, ...] = ()  # bu bulguyla birleştirilen diğer kurallar (ADR 0027)
    linked: tuple[str, ...] = ()  # aynı bileşenle ilgili diğer bulgular (statik ↔ dinamik, ADR 0028)
    # (ADR 0027 eki) Aynı kod noktasından gelen çökmenin, açıklamadakinden farklı istisna mesajları
    other_messages: tuple[str, ...] = ()


def component_link(name: str) -> str:
    """Aynı bileşenle ilgili statik ve dinamik bulguların ortak `link_key` değeri."""
    return f"component|{name}"


class FindingCandidate(ContractModel):
    """Oracle'ın veya statik analizörün önerdiği bulgu. Şiddet TAŞIMAZ (ADR 0006):
    şiddet `config/severity_rules.yaml`'dan bulgu yöneticisince atanır."""

    rule_id: str
    title: str
    category: FindingCategory
    confidence: Confidence
    fingerprint_key: (
        str  # core/fingerprint.py normalize fonksiyonlarıyla üretilmiş anahtar; bulgu yöneticisi hash'ler
    )
    description: str
    related_seqs: tuple[int, ...]
    message: str | None = None  # istisna mesajı: aynı bulgunun tekrarı farklı mesajla gelirse kaydedilir
    evidence_requests: tuple[str, ...] = ()  # "screenshot_now", "log_window:-5s:+2s", "ui_tree_now"
    cwe: str | None = None
    masvs: str | None = None
    extra: dict[str, Any] = Field(default_factory=dict)
    # (A12) Aynı `merge_key`'li adaylar, kuralları farklı olsa da tek bulgudur (ör. aynı stack'le çöken
    # deep link ve arayüz). `origin`: hatanın görüldüğü yol.
    merge_key: str | None = None
    origin: str | None = None
    # (A12) Aynı `link_key`'li AYRI bulgular raporda birbirine bağlanır (statik belirti ↔ dinamik kanıt).
    link_key: str | None = None
