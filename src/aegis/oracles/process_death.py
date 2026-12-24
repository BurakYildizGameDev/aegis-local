"""Süreç ölümü oracle'ı — TDD-1 §10 (STAB-DEATH-001, STAB-OOM-001), TDD-2 §6.8, §11.

Sürücü ölümü yalnızca **açıklanamadığında** bildirir: çökme/ANR'nin sonucu olan ölümler ve aracın
kendi durdurdukları (force-stop, reset) sürücüde elenir; exit-info varsa sebep eklenir ve beklenen
sebepler (`USER_REQUESTED`, `EXIT_SELF`…) düşürülür. Buraya gelen `PROCESS_DIED` bu yüzden
"sebebi bilinmeyen ölüm"dür (LIKELY); `OOM_KILL` düşük bellek öldürmesidir (CONFIRMED).
Parmak izi: sebep + ölümden önceki son pencere (Activity) adı.
"""

from __future__ import annotations

from typing import Any, ClassVar

from aegis.core.events import RunEvent
from aegis.core.findings import Confidence, FindingCandidate, FindingCategory
from aegis.core.models import Capability, DeviceEventType
from aegis.oracles.base import Oracle, OracleContext

DEATH = "STAB-DEATH-001"
OOM = "STAB-OOM-001"
TRANSLATED = (
    "Uygulama yalnızca ARM için derlenmiş, emülatör kodunu çevirerek çalıştırdı; ölüm çeviriciden gelmiş "
    "olabilir. Gerçek bir telefonda doğrulayın."
)
EVIDENCE = ("log_window:-10s:+2s",)


class ProcessDeathOracle(Oracle):
    rule_ids: ClassVar[tuple[str, ...]] = (DEATH, OOM)
    required_capabilities: ClassVar[frozenset[Capability]] = frozenset({Capability.CRASH_EVENTS})

    def __init__(self) -> None:
        self._window = "?"

    def on_event(self, ctx: OracleContext, event: RunEvent) -> list[FindingCandidate]:
        if event.kind == "screen_observed":
            if event.data.get("is_target_app"):
                self._window = str(event.data.get("window_name") or "?")
            return []
        if event.kind != "device_event":
            return []
        device_event: dict[str, Any] = event.data.get("event") or {}
        kind = device_event.get("type")
        if kind not in (DeviceEventType.PROCESS_DIED, DeviceEventType.OOM_KILL):
            return []
        meta: dict[str, Any] = device_event.get("metadata") or {}
        reason = str(meta.get("exit_reason") or "")
        oom = kind == DeviceEventType.OOM_KILL or reason == "LOW_MEMORY"
        detail = str(meta.get("exit_description") or meta.get("reason") or "")
        source = str(meta.get("source") or "?")
        if oom:
            return [
                FindingCandidate(
                    rule_id=OOM,
                    title=f"Uygulama düşük bellek nedeniyle sonlandırıldı ({self._window})",
                    category=FindingCategory.STABILITY,
                    confidence=Confidence.CONFIRMED,
                    fingerprint_key=f"oom|{self._window}",
                    description=f"Kaynak: {source}" + (f"; {detail}" if detail else ""),
                    related_seqs=(event.seq,),
                    evidence_requests=EVIDENCE,
                    extra={"pid": device_event.get("pid"), "exit_reason": reason or None},
                )
            ]
        label = reason or "UNKNOWN"
        return [
            FindingCandidate(
                rule_id=DEATH,
                title=f"Uygulama süreci beklenmedik biçimde sonlandı ({label}, {self._window})",
                category=FindingCategory.STABILITY,
                confidence=Confidence.POSSIBLE if meta.get("translated") else Confidence.LIKELY,
                fingerprint_key=f"{label}|{self._window}",
                description=(
                    f"Çökme veya ANR kaydı olmadan süreç {device_event.get('pid')} kayboldu "
                    f"(kaynak: {source}"
                    + (f", exit-info: {label}" if reason else ", exit-info yok")
                    + (f", {detail}" if detail else "")
                    + ")."
                    + (f" {TRANSLATED}" if meta.get("translated") else "")
                ),
                related_seqs=(event.seq,),
                evidence_requests=EVIDENCE,
                extra={
                    "pid": device_event.get("pid"),
                    "exit_reason": reason or None,
                    "exit_status": meta.get("exit_status"),
                },
            )
        ]
