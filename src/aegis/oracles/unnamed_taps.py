"""Adsız düğme oracle'ı — ADR 0094 (UX-A11Y-001).

Motor (`engine.unnamed_taps`) koşu sonunda, ekran okuyucunun adını okuyamayacağı dokunulabilir öğeleri tek
`unnamed_taps` olayında bildirir. Uygulama başına tek bulgu üretilir: neden aynıdır, ekran başına bulgu raporu
doldurur.
"""

from __future__ import annotations

from typing import Any, ClassVar

from aegis.core.events import RunEvent
from aegis.core.findings import Confidence, FindingCandidate, FindingCategory
from aegis.oracles.base import Oracle, OracleContext

RULE = "UX-A11Y-001"
SHOWN = 10


class UnnamedTapsOracle(Oracle):
    rule_ids: ClassVar[tuple[str, ...]] = (RULE,)

    def on_event(self, ctx: OracleContext, event: RunEvent) -> list[FindingCandidate]:
        if event.kind != "technical" or event.data.get("name") != "unnamed_taps":
            return []
        items = list(event.data.get("items") or [])
        if not items:
            return []
        total = int(event.data.get("total") or len(items))
        buttons = max(total, sum(int(i.get("count") or 1) for i in items))
        listed = "; ".join(_describe(i) for i in items[:SHOWN])
        more = f"; ve {total - SHOWN} yer daha" if total > SHOWN else ""
        return [
            FindingCandidate(
                rule_id=RULE,
                title=f"Ekran okuyucunun adını okuyamadığı düğme: {buttons} öğe",
                category=FindingCategory.STABILITY,
                confidence=Confidence.LIKELY,
                fingerprint_key="unnamed-taps",
                description=(
                    "Dokunulabilir öğenin metni, açıklaması ve içinde yazısı yok; ekran okuyucu kullanan "
                    f"kişi ne işe yaradığını öğrenemez. Öğeler: {listed}{more}. "
                    "`android:contentDescription`, Compose'da `Icon(contentDescription = …)` ya da "
                    "`Modifier.semantics` ile ad verin. Bu denetim tek bir kuraldır; erişilebilirlik "
                    "mevzuatına uygunluğu göstermez."
                ),
                related_seqs=(event.seq,),
                extra={"total": total, "buttons": buttons, "items": items},
            )
        ]


def _describe(item: dict[str, Any]) -> str:
    name = str(item.get("resource_id") or "").rsplit("/", 1)[-1]
    kind = str(item.get("class_name") or "").rsplit(".", 1)[-1]
    box = item.get("bounds") or {}
    place = f"x={box.get('x1')}–{box.get('x2')}, y={box.get('y1')}–{box.get('y2')}"
    count = int(item.get("count") or 1)
    alike = f", aynı yerde {count} düğme" if count > 1 else ""
    return f"{item.get('window_name')}: {name or kind} ({place}{alike})"
