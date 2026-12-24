"""Boş kalan ekran oracle'ı — Faz 22b, ADR 0057 (UX-BLANK-001).

Motor (`engine.blank_watch`), daha önce içerik göstermiş bir oyun penceresi tek renk kaldığında `blank_screen`
bildirir. Son `CAUSE_WINDOW_S` içinde çökme/ANR olduysa boşluk onun belirtisidir; ayrı bulgu üretilmez.
"""

from __future__ import annotations

from typing import ClassVar

from aegis.core.events import RunEvent
from aegis.core.findings import Confidence, FindingCandidate, FindingCategory
from aegis.oracles.base import Oracle, OracleContext

RULE = "UX-BLANK-001"
CAUSE_WINDOW_S = 30.0
_CAUSES = frozenset({"anr", "crash_managed", "crash_native"})
_AFTER = {
    "background": "arka plandan dönünce",
    "rotate": "ekran döndürülünce",
    "system": "sistem bellek uyarısından sonra",
}


class BlankScreenOracle(Oracle):
    rule_ids: ClassVar[tuple[str, ...]] = (RULE,)

    def on_event(self, ctx: OracleContext, event: RunEvent) -> list[FindingCandidate]:
        if event.kind != "technical" or event.data.get("name") != "blank_screen":
            return []
        recent = ctx.recent_events({"device_event"}, CAUSE_WINDOW_S)
        if any((e.data.get("event") or {}).get("type") in _CAUSES for e in recent):
            return []
        window = str(event.data.get("window_name") or "")
        after = str(event.data.get("after") or "")
        when = _AFTER.get(after, "")
        return [
            FindingCandidate(
                rule_id=RULE,
                title=f"Ekran boş kaldı ({window}){f': {when}' if when else ''}",
                category=FindingCategory.STABILITY,
                confidence=Confidence.POSSIBLE,
                fingerprint_key=f"blank|{window}|{after}",
                description=(
                    f"Daha önce içerik gösteren ekran {event.data.get('seconds')} sn ve "
                    f"{event.data.get('actions')} aksiyon boyunca tek renk kaldı. Çizim yüzeyi kaybolmuş "
                    "ya da yükleme bitmemiş olabilir."
                ),
                related_seqs=(event.seq,),
                evidence_requests=("screenshot_now",),
                extra={"window_name": window, "after": after},
            )
        ]
