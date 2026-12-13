"""Yansıma — TDD-1 §10 (NET-REFL-001), ADR 0030.

HTML yanıtında istekteki bir değerin `<` karakteri kodlanmadan geri dönmesi. JSON API'lerin girdiyi olduğu
gibi döndürmesi normaldir (kaydedilen not gibi) ve sayılmaz. Karşılaştırma maskelemeden ve kısaltmadan önce
proxy sürecinde yapılır (`FlowSummary.reflections`).
"""

from __future__ import annotations

from typing import ClassVar

from aegis.core.events import RunEvent
from aegis.core.findings import Confidence, FindingCandidate, FindingCategory
from aegis.oracles.base import Oracle, OracleContext
from aegis.oracles.network.common import endpoint, endpoint_key, server_flow

RULE = "NET-REFL-001"


class ReflectionOracle(Oracle):
    rule_ids: ClassVar[tuple[str, ...]] = (RULE,)

    def on_event(self, ctx: OracleContext, event: RunEvent) -> list[FindingCandidate]:
        flow = server_flow(event)
        if flow is None:
            return []
        return [
            FindingCandidate(
                rule_id=RULE,
                title=f"Girdi HTML yanıtında kodlanmamış: {flow.path_template} ({hit.name or 'gövde'})",
                category=FindingCategory.NETWORK,
                confidence=Confidence.POSSIBLE,
                fingerprint_key=f"{endpoint_key(flow)}|{hit.name or ''}",
                description=(
                    f"`{endpoint(flow)}` yanıtı, istekteki `{hit.name or 'gövde'}` değerini HTML içine "
                    f"kodlamadan koyuyor: `{hit.value}`. Yanıt WebView'de ya da tarayıcıda açılırsa "
                    "betik çalıştırılabilir (XSS). Değeri HTML'e yazarken kodlayın."
                ),
                related_seqs=(event.seq,),
                cwe="CWE-79",
                masvs="MASVS-PLATFORM-2",
                extra={"flow_id": flow.flow_id, "field": hit.name, "part": hit.part},
            )
            for hit in flow.reflections
        ]
