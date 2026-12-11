"""Girdi uzunluğu oracle'ı — TDD-1 §8.2, §10 (INP-LEN-001).

Sınır aşımı payload'undan (≥ 10.000 karakter) sonra sürücü alanı geri okur (`text_after`). Alan
metni kesmeden kabul ettiyse (`maxLength` yok) bilgi amaçlı bulgu: istemci sınırı yok, sunucu
tarafı sınır ayrıca test edilmeli. Alan metni kestiyse bulgu yoktur.

Olay günlüğünde uzun metinler kısaltıldığı için gerçek uzunluk `achieved.text_after_length`'den,
gönderilen uzunluk ise motorun tuttuğu aksiyondan (`recent_actions`) okunur.
"""

from __future__ import annotations

from typing import ClassVar

from aegis.core.events import RunEvent
from aegis.core.findings import Confidence, FindingCandidate, FindingCategory
from aegis.core.models import Action, ActionType
from aegis.oracles.base import Oracle, OracleContext

RULE = "INP-LEN-001"
THRESHOLD = 10_000


def _field_key(action: Action) -> str:
    target = action.target
    if target is None:
        return "?"
    return target.resource_id or target.content_desc or f"{target.class_name}|{target.structural_path}"


class InputLengthOracle(Oracle):
    rule_ids: ClassVar[tuple[str, ...]] = (RULE,)

    def on_event(self, ctx: OracleContext, event: RunEvent) -> list[FindingCandidate]:
        if event.kind != "action_performed":
            return []
        result = event.data.get("result") or {}
        if not result.get("ok"):
            return []
        action_id = result.get("action_id")
        action = next((a for a in reversed(ctx.recent_actions(5)) if a.action_id == action_id), None)
        if action is None or action.type is not ActionType.INPUT_TEXT or action.payload is None:
            return []
        sent = len(action.payload)
        if sent < THRESHOLD:
            return []
        achieved = result.get("achieved") or {}
        kept = achieved.get("text_after_length")
        if kept is None:
            text = result.get("text_after")
            if text is None:
                return []  # geri okunamadı: karar verilemez
            kept = len(text)
        if int(kept) < THRESHOLD:
            return []
        field = _field_key(action)
        return [
            FindingCandidate(
                rule_id=RULE,
                title=f"Alan {sent} karakteri kesmeden kabul etti ({field})",
                category=FindingCategory.DYNAMIC_SECURITY,
                confidence=Confidence.CONFIRMED,
                fingerprint_key=f"{RULE}|{field}",
                description=(
                    f"{sent} karakterlik girdi alana yazıldı ve geri okunduğunda {kept} karakter vardı: "
                    "istemci tarafında uzunluk sınırı (maxLength) yok. Sunucu tarafı sınırı ve çok uzun "
                    "değerlerin saklanması/gösterilmesi ayrıca test edilmeli."
                ),
                related_seqs=(event.seq,),
                extra={
                    "field": field,
                    "sent_len": sent,
                    "kept_len": int(kept),
                    "payload_id": action.payload_id,
                },
            )
        ]
