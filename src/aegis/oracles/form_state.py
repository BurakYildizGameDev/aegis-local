"""Form metni oracle'ı — ADR 0092 (STAB-STATE-001).

Stres motoru (`engine.stress`, `process_death`) forma metin yazar, uygulamayı arka planda öldürür ve son
görevlerden açar. Aynı form iki denemede de metinsiz döndüyse `form_text_lost` bildirilir. Son
`CAUSE_WINDOW_S` içinde çökme/ANR olduysa kayıp onun belirtisidir; ayrı bulgu üretilmez.
"""

from __future__ import annotations

from typing import ClassVar

from aegis.core.events import RunEvent
from aegis.core.findings import Confidence, FindingCandidate, FindingCategory
from aegis.oracles.base import Oracle, OracleContext

RULE = "STAB-STATE-001"
CAUSE_WINDOW_S = 30.0
_CAUSES = frozenset({"anr", "crash_managed", "crash_native"})


class FormStateOracle(Oracle):
    rule_ids: ClassVar[tuple[str, ...]] = (RULE,)

    def on_event(self, ctx: OracleContext, event: RunEvent) -> list[FindingCandidate]:
        if event.kind != "technical" or event.data.get("name") != "form_text_lost":
            return []
        recent = ctx.recent_events({"device_event"}, CAUSE_WINDOW_S)
        if any((e.data.get("event") or {}).get("type") in _CAUSES for e in recent):
            return []
        window = str(event.data.get("window_name") or "")
        name = str(event.data.get("field") or "").rsplit("/", 1)[-1]
        where = f"{window}, {name}" if name else window
        return [
            FindingCandidate(
                rule_id=RULE,
                title=f"Arka planda kapatılınca formda yazılan metin kayboluyor ({where})",
                category=FindingCategory.STABILITY,
                confidence=Confidence.LIKELY,
                fingerprint_key=f"form-text|{window}|{name}",
                description=(
                    "Forma metin yazıldı, uygulama arka plana alındı ve sistem onu kapattı. Son görevlerden "
                    "açılınca aynı form geldi ama yazılan metin yoktu; "
                    f"{event.data.get('attempts')} denemede de böyle oldu. Sistem bellek açmak için arka "
                    "plandaki uygulamayı her an kapatabilir. Metni `onSaveInstanceState`, `SavedStateHandle` "
                    "ya da Compose'da `rememberSaveable` ile saklayın."
                ),
                related_seqs=(event.seq,),
                evidence_requests=("screenshot_now", "ui_tree_now"),
                extra={"window_name": window, "field": name},
            )
        ]
