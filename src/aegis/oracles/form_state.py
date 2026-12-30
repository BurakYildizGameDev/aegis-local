"""Form metni oracle'ı — ADR 0092 (STAB-STATE-001).

Stres motoru (`engine.stress`, `process_death`) forma metin yazar, uygulamayı arka planda öldürür ve son
görevlerden açar. Aynı form iki denemede de metinsiz döndüyse `form_text_lost` bildirilir. Denemeler
sırasında çökme/ANR olduysa kayıp onun belirtisidir; ayrı bulgu üretilmez. Denemelerden önceki çökme sayılmaz.
"""

from __future__ import annotations

from typing import ClassVar

from aegis.core.events import RunEvent
from aegis.core.findings import Confidence, FindingCandidate, FindingCategory
from aegis.oracles.base import Oracle, OracleContext

RULE = "STAB-STATE-001"
CAUSE_WINDOW_S = 60.0  # iki denemeden uzun
_CAUSES = frozenset({"anr", "crash_managed", "crash_native"})


def _writes_marker(event: RunEvent) -> bool:
    """Denemenin ilk adımı: forma işaret metni yazılması."""
    action = event.data.get("action") or {}
    return action.get("type") == "input_text" and "stress" in (action.get("params") or {})


class FormStateOracle(Oracle):
    rule_ids: ClassVar[tuple[str, ...]] = (RULE,)

    def on_event(self, ctx: OracleContext, event: RunEvent) -> list[FindingCandidate]:
        if event.kind != "technical" or event.data.get("name") != "form_text_lost":
            return []
        recent = ctx.recent_events({"device_event", "action_planned"}, CAUSE_WINDOW_S)
        tries = [i for i, e in enumerate(recent) if _writes_marker(e)][
            -int(event.data.get("attempts") or 1) :
        ]
        during = recent[tries[0] :] if tries else recent
        if any((e.data.get("event") or {}).get("type") in _CAUSES for e in during):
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
