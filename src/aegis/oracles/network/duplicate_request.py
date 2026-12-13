"""Çift gönderim — TDD-1 §9, §10 (NET-DUP-001), ADR 0030.

Motor her akışa, penceresine düştüğü hızlı dokunmayı (`rapid_tap_action`) yazar. Aynı hızlı dokunma içinde
başarıyla tamamlanan, yöntemi idempotent olmayan ve içeriği aynı iki istek: sunucu işlemi iki kez yaptı.
Sayılmayanlar: başarısız isteğin yinelenmesi (doğru davranıştır) ve `Idempotency-Key` taşıyanlar.
"""

from __future__ import annotations

from typing import ClassVar

from aegis.core.events import RunEvent
from aegis.core.findings import Confidence, FindingCandidate, FindingCategory
from aegis.core.network import MUTATING_METHODS
from aegis.oracles.base import Oracle, OracleContext
from aegis.oracles.network.common import app_flow, endpoint, endpoint_key

RULE = "NET-DUP-001"
_IDEMPOTENCY = ("idempotency-key", "x-idempotency-key")


class DuplicateRequestOracle(Oracle):
    rule_ids: ClassVar[tuple[str, ...]] = (RULE,)

    def __init__(self) -> None:
        self._seen: dict[tuple[str, ...], tuple[str, float]] = {}  # istek → ilk akış, zamanı
        self._reported: set[tuple[str, ...]] = set()

    def on_event(self, ctx: OracleContext, event: RunEvent) -> list[FindingCandidate]:
        tap = event.data.get("rapid_tap_action")
        flow = app_flow(event) if tap else None
        if flow is None or flow.method not in MUTATING_METHODS or not 200 <= (flow.status or 0) < 400:
            return []
        if any(name in flow.req_headers for name in _IDEMPOTENCY):
            return []
        where = (flow.scheme, flow.host, str(flow.port), flow.path)
        key = (str(tap), flow.method, *where, flow.query or "", flow.req_body_sha256 or "")
        first = self._seen.setdefault(key, (flow.flow_id, flow.ts_request))
        if first[0] == flow.flow_id or key in self._reported:
            return []
        self._reported.add(key)  # bir hızlı dokunma = bir görülme; kaç istek olduğu sayıyı şişirmesin
        gap = abs(flow.ts_request - first[1]) * 1000
        return [
            FindingCandidate(
                rule_id=RULE,
                title=f"Çift gönderim: {flow.method} {flow.path_template}",
                category=FindingCategory.NETWORK,
                confidence=Confidence.LIKELY,
                fingerprint_key=endpoint_key(flow),
                description=(
                    f"Düğmeye hızlı dokununca `{endpoint(flow)}` aynı içerikle birden çok kez gönderildi "
                    f"({first[0]} ve {flow.flow_id}, {gap:.0f} ms arayla) ve sunucu kabul etti: "
                    "kayıt ya da ödeme yinelenebilir. İlk dokunuşta düğmeyi kapatın; sunucuda istek "
                    "kimliğiyle (`Idempotency-Key`) tekrarları ayıklayın."
                ),
                related_seqs=(event.seq,),
                cwe="CWE-837",
                extra={"flow_ids": [first[0], flow.flow_id], "rapid_tap_action": tap},
            )
        ]
