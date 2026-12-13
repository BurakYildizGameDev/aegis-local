"""Sunucu hataları — TDD-1 §10 (NET-5XX-001/002), ADR 0030.

- NET-5XX-002: 5xx gövdesinde SQL hatası ya da stack trace (bilgi sızıntısı; çoğu kez enjeksiyon belirtisi).
- NET-5XX-001: fuzz girdisini taşıyan isteğe 5xx. Ağ geçidi hataları (502–504) girdiden doğmaz, sayılmaz.

Aracın bozduğu ya da kayıttan verdiği yanıtlar sayılmaz.
"""

from __future__ import annotations

import re
from typing import ClassVar

from aegis.core.events import RunEvent
from aegis.core.findings import Confidence, FindingCandidate, FindingCategory
from aegis.core.models import Action, ActionType
from aegis.core.network import FlowSummary
from aegis.core.redaction import redaction_token
from aegis.oracles.base import Oracle, OracleContext
from aegis.oracles.network.common import endpoint, endpoint_key, request_values, server_flow

RULE_INPUT = "NET-5XX-001"
RULE_TRACE = "NET-5XX-002"
RECENT_ACTIONS = 20
MIN_PARTIAL = 8  # kesilmiş gövdede parça olarak aranacak en kısa payload
_GATEWAY = frozenset({502, 503, 504})
_TRACES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "SQL hatası",
        re.compile(
            r"SQLSTATE\b|SQL syntax|\bORA-\d{5}\b|sqlite3?\.\w*(?:Error|Exception)|SQLite\w*Exception"
            r"|PG::\w+|psycopg2?\.|unterminated quoted string|java\.sql\.SQL\w*Exception|SqlException",
            re.IGNORECASE,
        ),
    ),
    (
        "stack trace",
        re.compile(
            r"Traceback \(most recent call last\)|\bat [\w$.<>]+\([\w$]+\.(?:java|kt|scala):\d+\)"
            r"|\bat java\.|\bat [^\n]+ in [^\n]+\.cs:line \d+|\bat [^\n]+\.(?:js|ts):\d+:\d+"
            r"|#\d+ [^\n]+\.php\(\d+\)|goroutine \d+ \[running\]"
        ),
    ),
)


class ServerErrorOracle(Oracle):
    rule_ids: ClassVar[tuple[str, ...]] = (RULE_INPUT, RULE_TRACE)

    def on_event(self, ctx: OracleContext, event: RunEvent) -> list[FindingCandidate]:
        flow = server_flow(event)
        if flow is None or flow.status is None or flow.status < 500:
            return []
        cause = self._cause(ctx, flow)
        entered = f" Tetikleyen girdi: `{cause.payload_id}`." if cause is not None else ""
        related = {"flow_id": flow.flow_id, "payload_id": cause.payload_id if cause is not None else None}
        for label, pattern in _TRACES:
            match = pattern.search(flow.resp_body_excerpt or "")
            if match is None:
                continue
            return [
                FindingCandidate(
                    rule_id=RULE_TRACE,
                    title=f"Sunucu hata yanıtında {label} sızıyor: {flow.method} {flow.path_template}",
                    category=FindingCategory.NETWORK,
                    confidence=Confidence.LIKELY,
                    fingerprint_key=f"{endpoint_key(flow)}|{label}",
                    description=(
                        f"`{endpoint(flow)}` isteği {flow.status} döndü ve yanıt gövdesinde {label} var "
                        f"(`{match.group()[:80]}`).{entered} Sunucunun iç yapısı istemciye açılıyor; SQL "
                        "hatasıysa girdi sorguya birleştiriliyor olabilir. Hata ayrıntısını yanıta yazmayın, "
                        "sorgularda parametre kullanın."
                    ),
                    related_seqs=(event.seq,),
                    cwe="CWE-209",
                    masvs="MASVS-CODE-4",
                    extra=related,
                )
            ]
        if cause is None or flow.status in _GATEWAY:
            return []
        return [
            FindingCandidate(
                rule_id=RULE_INPUT,
                title=f"Beklenmeyen girdiye {flow.status} yanıtı: {flow.method} {flow.path_template}",
                category=FindingCategory.NETWORK,
                confidence=Confidence.POSSIBLE,
                fingerprint_key=endpoint_key(flow),
                description=(
                    f"`{endpoint(flow)}` isteği, forma girilen beklenmeyen değerle {flow.status} döndü."
                    f"{entered} Sunucu geçersiz girdiyi 4xx ile reddetmeli."
                ),
                related_seqs=(event.seq,),
                cwe="CWE-20",
                extra=related,
            )
        ]

    @staticmethod
    def _cause(ctx: OracleContext, flow: FlowSummary) -> Action | None:
        """İsteğin taşıdığı son fuzz girdisi. Maskelenen alanlarda maske belirteci karşılaştırılır."""
        values = request_values(flow)
        body = flow.req_body_excerpt or ""
        for action in reversed(ctx.recent_actions(RECENT_ACTIONS)):
            text = action.payload
            if action.type is not ActionType.INPUT_TEXT or not text or not action.payload_id:
                continue
            if action.payload_id.startswith("valid."):
                continue  # formu geçirmek için yazılan geçerli değer
            if text in values or redaction_token(text) in values:
                return action
            if len(text) >= MIN_PARTIAL and text[:100] in body:
                return action
        return None
