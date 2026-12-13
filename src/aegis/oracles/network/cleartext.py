"""Şifresiz HTTP — TDD-1 §10 (NET-CLEAR-001/002), ADR 0030.

- NET-CLEAR-002: düz HTTP'de kimlik bilgisi (parola/token alanı, `Authorization`, oturum çerezi) ya da parola
  canary'si. Yerel sunucuda da açılır: aynı kod yayında gerçek adresle çalışır.
- NET-CLEAR-001: yerel olmayan bir adrese düz HTTP isteği. Adres başına tek bulgu.
"""

from __future__ import annotations

from typing import ClassVar

from aegis.core.events import RunEvent
from aegis.core.findings import FindingCandidate, FindingCategory
from aegis.core.network import FlowSummary, is_local_host
from aegis.oracles.base import Oracle, OracleContext
from aegis.oracles.network.common import app_flow, endpoint, endpoint_key, owner_confidence

RULE_ANY = "NET-CLEAR-001"
RULE_SECRET = "NET-CLEAR-002"
_PARTS = {
    "request_url": "istek adresi",
    "request_header": "istek başlığı",
    "request_body": "istek gövdesi",
    "response_header": "yanıt başlığı",
    "response_body": "yanıt gövdesi",
}


class CleartextOracle(Oracle):
    rule_ids: ClassVar[tuple[str, ...]] = (RULE_ANY, RULE_SECRET)

    def on_event(self, ctx: OracleContext, event: RunEvent) -> list[FindingCandidate]:
        flow = app_flow(event)
        if flow is None or flow.scheme != "http":
            return []
        secrets = self._secrets(ctx, flow)
        local = is_local_host(flow.host)
        if secrets:
            where = ", ".join(f"`{name}` ({_PARTS[part]})" for part, name in secrets)
            note = (
                " Adres yerel bir geliştirme sunucusu; yayın sürümünde de HTTP kullanılmadığını doğrulayın."
                if local
                else ""
            )
            return [
                FindingCandidate(
                    rule_id=RULE_SECRET,
                    title=f"Kimlik bilgisi şifresiz HTTP ile gidiyor: {flow.method} {flow.path_template}",
                    category=FindingCategory.NETWORK,
                    confidence=owner_confidence(event),
                    fingerprint_key=endpoint_key(flow),
                    description=(
                        f"`{endpoint(flow)}` isteği şifrelenmeden gönderildi ve kimlik bilgisi taşıyor: "
                        f"{where}. Aynı ağdaki herkes bu değerleri okuyabilir. HTTPS kullanın ve "
                        f"`cleartextTrafficPermitted` iznini kaldırın.{note}"
                    ),
                    related_seqs=(event.seq,),
                    cwe="CWE-319",
                    masvs="MASVS-NETWORK-1",
                    extra={"flow_id": flow.flow_id, "fields": [name for _, name in secrets]},
                )
            ]
        if local:
            return []
        return [
            FindingCandidate(
                rule_id=RULE_ANY,
                title=f"Şifresiz HTTP isteği: {flow.host}",
                category=FindingCategory.NETWORK,
                confidence=owner_confidence(event),
                fingerprint_key=flow.host,
                description=(
                    f"`{endpoint(flow)}` isteği şifrelenmeden gönderildi. Ağdaki biri isteği okuyabilir ve "
                    "yanıtı değiştirebilir. HTTPS kullanın."
                ),
                related_seqs=(event.seq,),
                cwe="CWE-319",
                masvs="MASVS-NETWORK-1",
                extra={"flow_id": flow.flow_id},
            )
        ]

    @staticmethod
    def _secrets(ctx: OracleContext, flow: FlowSummary) -> list[tuple[str, str]]:
        found = {(c.part, c.name): None for c in flow.credentials}
        for hit in flow.canaries:
            info = ctx.canary_registry().info(hit.canary)
            if info is not None and info.kind == "password" and hit.part.startswith("request_"):
                found.setdefault((hit.part, hit.name or "parola"), None)
        return list(found)
