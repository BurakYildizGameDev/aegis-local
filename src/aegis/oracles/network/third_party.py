"""Kullanıcı girdisi üçüncü tarafa gidiyor — TDD-1 §8.4, §10 (PRIV-3P-001), ADR 0030.

Hangi adresin uygulamaya ait olduğunu araç bilemez. Kapsam dosyası varsa `network.allowed_hosts` dışındaki
adresler üçüncü taraftır. Yoksa yalnızca bilinen analitik, reklam ve hata izleme adresleri sayılır: aksi hâlde
uygulamanın kendi sunucusu da "üçüncü taraf" görünürdü.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import ClassVar

from aegis.core.events import RunEvent
from aegis.core.findings import Confidence, FindingCandidate, FindingCategory
from aegis.core.network import is_local_host
from aegis.core.scope import HostPattern
from aegis.oracles.base import Oracle, OracleContext
from aegis.oracles.network.common import app_flow, endpoint

RULE = "PRIV-3P-001"
TRACKERS = (
    "google-analytics.com",
    "app-measurement.com",
    "doubleclick.net",
    "googleadservices.com",
    "crashlytics.com",
    "firebaselogging-pa.googleapis.com",
    "graph.facebook.com",
    "appsflyer.com",
    "adjust.com",
    "amplitude.com",
    "mixpanel.com",
    "segment.io",
    "segment.com",
    "branch.io",
    "onesignal.com",
    "sentry.io",
    "bugsnag.com",
    "datadoghq.com",
    "datadoghq.eu",
    "newrelic.com",
    "nr-data.net",
    "hotjar.com",
    "clarity.ms",
    "applovin.com",
    "unity3d.com",
)
_KINDS = {
    "password": "parola",
    "email": "e-posta",
    "phone": "telefon",
    "number": "sayı",
    "search": "arama metni",
    "url": "adres",
}


class ThirdPartyLeakOracle(Oracle):
    rule_ids: ClassVar[tuple[str, ...]] = (RULE,)

    def __init__(self, first_party: Sequence[str] = ()) -> None:
        self._own = [HostPattern.parse(pattern) for pattern in first_party]

    def third_party(self, host: str, port: int) -> bool:
        if is_local_host(host):
            return False
        if self._own:
            return not any(pattern.matches(host, port) for pattern in self._own)
        return any(host == tracker or host.endswith("." + tracker) for tracker in TRACKERS)

    def on_event(self, ctx: OracleContext, event: RunEvent) -> list[FindingCandidate]:
        flow = app_flow(event)
        if flow is None or not flow.canaries or not self.third_party(flow.host, flow.port):
            return []
        sent: dict[str, str] = {}  # girdi türü → alan adı
        for hit in flow.canaries:
            info = ctx.canary_registry().info(hit.canary)
            if info is not None and hit.part.startswith("request_"):
                sent.setdefault(info.kind, hit.name or hit.part)
        return [
            FindingCandidate(
                rule_id=RULE,
                title=f"Kullanıcı girdisi üçüncü tarafa gidiyor: {flow.host} ({_KINDS.get(kind, 'metin')})",
                category=FindingCategory.PRIVACY,
                confidence=Confidence.CONFIRMED,
                fingerprint_key=f"{flow.host}|{kind}",
                description=(
                    f"Forma girilen {_KINDS.get(kind, 'metin')} değeri `{endpoint(flow)}` isteğinin `{name}` "
                    "alanında uygulamanın sunucusu olmayan bir adrese gitti. Kullanıcı girdisini "
                    "analitik ve hata izleme olaylarına eklemeyin; gerekiyorsa gizlilik "
                    "bildiriminde belirtin."
                ),
                related_seqs=(event.seq,),
                cwe="CWE-359",
                masvs="MASVS-PRIVACY-1",
                extra={"flow_id": flow.flow_id, "field": name, "kind": kind},
            )
            for kind, name in sent.items()
        ]
