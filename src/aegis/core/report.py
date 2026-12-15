"""`report.json` şeması — TDD-1 §16.2.

Rapor yalnızca `events.jsonl` ve kanıt dizininden türetilir (ADR 0003); bu modeller o çıktının
sözleşmesidir. `limitations` zorunludur: aracın yapamadıklarını açıkça söylemek yanlış güveni önler
("0 ağ bulgusu" ≠ "ağ güvenli", trafik hiç yakalanmadıysa).
"""

from __future__ import annotations

from typing import Any

from pydantic import Field

from aegis.core.findings import Finding, Severity
from aegis.core.fingerprint import FINGERPRINT_VERSION
from aegis.core.models import SCHEMA_VERSION, AppInfo, ContractModel, DeviceInfo
from aegis.core.suppressions import SuppressedFinding


class ReportRun(ContractModel):
    run_id: str
    app: AppInfo | None = None
    device: DeviceInfo | None = None
    started_at: str  # ISO-8601 duvar saati
    duration_s: float
    mode: str
    master_seed: int
    tool_version: str
    config_sha256: str | None = None
    reason: str = ""  # (A16) koşunun bitiş nedeni (`run_finished`); boş: koşu yarıda kesilmiş


class ReportSummary(ContractModel):
    screens_discovered: int = 0
    declared_screens: int = 0
    screen_coverage: float | None = None
    actions: int = 0
    findings_by_severity: dict[Severity, int] = Field(default_factory=dict)
    peak_memory_kb: int | None = None
    crashes: int = 0
    unique_crashes: int = 0
    network_flows: int = 0
    endpoints: int = 0


class Report(ContractModel):
    schema_version: str = SCHEMA_VERSION
    fingerprint_version: int = FINGERPRINT_VERSION  # aegis diff yalnızca aynı sürümleri karşılaştırır
    run: ReportRun
    summary: ReportSummary = Field(default_factory=ReportSummary)
    findings: tuple[Finding, ...] = ()  # bastırılanlar hariç
    suppressed: tuple[SuppressedFinding, ...] = ()  # (A16) gerekçesiyle (ADR 0035)
    static: dict[str, Any] = Field(default_factory=dict)
    network: dict[str, Any] = Field(default_factory=dict)
    coverage: dict[str, Any] = Field(default_factory=dict)
    # Stres senaryoları ve GERÇEKLEŞEN zamanlamalar (rapid tap aralığı ort/p95/maks, döndürme gecikmesi,
    # süreç ölümü/geri yükleme) — TDD-1 §9 dürüstlük kuralı; ADR 0021.
    stress: dict[str, Any] = Field(default_factory=dict)
    # (A12) Bileşen fazı: bütçe, denenen bileşenler ve vaka sayıları (ADR 0028).
    components: dict[str, Any] = Field(default_factory=dict)
    # (A10) Replay koşusu özeti: özgün koşu, hedef bulgu, yeniden üretildi mi, sapmalar (ADR 0024).
    replay: dict[str, Any] = Field(default_factory=dict)
    limitations: tuple[str, ...]
