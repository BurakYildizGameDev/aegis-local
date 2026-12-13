"""HTTPS içeriği görülemiyor — TDD-2 §7.4, §11 (NET-TLS-001), ADR 0029.

İstemcinin proxy sertifikasını reddetmesi bir güvenlik hatası değildir (sabitleme olumlu bir önlemdir); bulgu,
raporun bu adresteki trafiği NEDEN göstermediğini söyler. Sistem servislerinin ve öndeki başka uygulamanın
retleri sayılmaz: motor olayın sahibini `owner` alanına yazar.
"""

from __future__ import annotations

from typing import ClassVar

from aegis.core.events import RunEvent
from aegis.core.findings import Confidence, FindingCandidate, FindingCategory
from aegis.core.network import TrafficOwner
from aegis.oracles.base import Oracle, OracleContext

RULE = "NET-TLS-001"


class TlsFailureOracle(Oracle):
    rule_ids: ClassVar[tuple[str, ...]] = (RULE,)

    def on_event(self, ctx: OracleContext, event: RunEvent) -> list[FindingCandidate]:
        data = event.data
        if event.kind != "technical" or data.get("name") != "tls_failed_client":
            return []
        if not data.get("confirmed") or data.get("owner") != TrafficOwner.APP.value:
            return []
        host = str(data.get("host") or "?")
        return [
            FindingCandidate(
                rule_id=RULE,
                title=f"HTTPS içeriği görülemedi: {host}",
                category=FindingCategory.NETWORK,
                confidence=Confidence.CONFIRMED,
                fingerprint_key=host,
                description=(
                    f"Uygulama `{host}:{data.get('port')}` bağlantısında proxy sertifikasını reddetti: "
                    "AegisLocal'ın CA'sına güvenmiyor ya da sertifika sabitleme kullanıyor. Bu adresteki "
                    "istekler incelenmedi. Kendi uygulamanızda görmek için debug build'e `debug-overrides` "
                    "ekleyin: `aegis cert export --format android-res`; root'lu emülatörde release build "
                    "için `network.ca_strategy: system_store_root` kullanın."
                ),
                related_seqs=(event.seq,),
                masvs="MASVS-NETWORK-2",
                extra={"host": host, "port": data.get("port")},
            )
        ]
