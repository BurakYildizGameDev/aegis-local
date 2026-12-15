"""ANR oracle'ı — TDD-1 §10 (STAB-ANR-001), TDD-2 §11.

Kaynaklar: sürücünün `ANR` cihaz olayı (Android: `am_anr` + `ANR in` bloğu, tekilleştirilmiş) ve
"yanıt vermiyor" sistem diyaloğu. Diyalog yalnızca **yedek** kaynaktır: aynı ANR'nin log olayı
`DIALOG_GRACE_S` içinde gelirse diyalog ayrıca bulgu üretmez (bir ANR → bir bulgu). Başka bir uygulamanın
diyaloğu (`metadata.other_app`, ör. başlatıcı yanıt vermiyor) hedefin bulgusu değildir (A17).
Parmak izi: `normalize_anr` (sebep kategorisi + ana thread frame'leri, yoksa Activity).
"""

from __future__ import annotations

from typing import Any, ClassVar

from aegis.core.events import RunEvent
from aegis.core.findings import Confidence, FindingCandidate, FindingCategory
from aegis.core.fingerprint import anr_category, normalize_anr
from aegis.core.models import Capability, DeviceEventType
from aegis.oracles.base import Oracle, OracleContext

RULE = "STAB-ANR-001"
DIALOG_GRACE_S = 15.0
EVIDENCE = ("screenshot_now", "ui_tree_now", "log_window:-10s:+2s")
_ANR_DIALOG = "app_anr"


class AnrOracle(Oracle):
    rule_ids: ClassVar[tuple[str, ...]] = (RULE,)
    required_capabilities: ClassVar[frozenset[Capability]] = frozenset({Capability.CRASH_EVENTS})

    def __init__(self) -> None:
        self._last_anr_ts: float | None = None
        self._pending_dialog: RunEvent | None = None

    def on_event(self, ctx: OracleContext, event: RunEvent) -> list[FindingCandidate]:
        out = self._expire_dialog(event.ts)
        if event.kind != "device_event":
            return out
        device_event: dict[str, Any] = event.data.get("event") or {}
        kind = device_event.get("type")
        if kind == DeviceEventType.ANR:
            self._last_anr_ts = event.ts
            self._pending_dialog = None  # diyalog bu ANR'nin parçası
            return [*out, self._from_event(event, device_event)]
        meta = device_event.get("metadata") or {}
        own_dialog = meta.get("dialog") == _ANR_DIALOG and not meta.get("other_app")
        if kind == DeviceEventType.SYSTEM_DIALOG and own_dialog:
            recent = self._last_anr_ts is not None and event.ts - self._last_anr_ts <= DIALOG_GRACE_S
            if not recent and self._pending_dialog is None:
                self._pending_dialog = event
        return out

    def finalize(self, ctx: OracleContext) -> list[FindingCandidate]:
        pending, self._pending_dialog = self._pending_dialog, None
        return [self._from_dialog(pending)] if pending is not None else []

    def _expire_dialog(self, now: float) -> list[FindingCandidate]:
        pending = self._pending_dialog
        if pending is None or now - pending.ts < DIALOG_GRACE_S:
            return []
        self._pending_dialog = None
        return [self._from_dialog(pending)]

    @staticmethod
    def _from_event(event: RunEvent, device_event: dict[str, Any]) -> FindingCandidate:
        meta: dict[str, Any] = device_event.get("metadata") or {}
        reason = str(meta.get("reason") or device_event.get("summary") or "")
        activity = str(meta.get("activity") or "") or None
        key = normalize_anr(reason, str(device_event.get("raw", "")), activity)
        category = anr_category(reason)
        where = f" ({activity})" if activity else ""
        return FindingCandidate(
            rule_id=RULE,
            title=f"Uygulama yanıt vermiyor (ANR, {category}){where}",
            category=FindingCategory.STABILITY,
            confidence=Confidence.CONFIRMED,
            fingerprint_key=key,
            description=(reason or str(device_event.get("summary", "ANR")))[:1000],
            related_seqs=(event.seq,),
            evidence_requests=EVIDENCE,
            extra={"anr_category": category, "pid": device_event.get("pid"), "source": meta.get("source")},
        )

    @staticmethod
    def _from_dialog(event: RunEvent) -> FindingCandidate:
        meta: dict[str, Any] = (event.data.get("event") or {}).get("metadata") or {}
        package = str(meta.get("package") or "?")
        return FindingCandidate(
            rule_id=RULE,
            title="Uygulama yanıt vermiyor (sistem diyaloğu)",
            category=FindingCategory.STABILITY,
            confidence=Confidence.CONFIRMED,
            fingerprint_key=normalize_anr("", "", package),
            description=str(meta.get("message") or "'yanıt vermiyor' diyaloğu görüldü; ANR log kaydı yok"),
            related_seqs=(event.seq,),
            evidence_requests=EVIDENCE,
            extra={"source": "system_dialog"},
        )
