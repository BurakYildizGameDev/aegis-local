"""Ağ akışı sözleşme modelleri — TDD-1 §14.2, ADR 0007, ADR 0015.

`FlowSummary`, proxy sürecinin ürettiği maskelenmiş akış özetidir; `network_flow` olayının verisi budur.
Oracle'lar ve rapor yalnızca bunu görür (ham trafik `network/flows.mitm`'dedir).
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from aegis.core.models import ContractModel

FlowPart = Literal["request_url", "request_header", "request_body", "response_header", "response_body"]


class FlowCanary(ContractModel):
    """Akışta görülen bir canary ya da izlenen sır. Sırda değerin kendisi değil maske belirteci yazılır."""

    canary: str
    part: FlowPart
    name: str | None = None  # sorgu anahtarı, başlık adı ya da gövde alanı (biliniyorsa)


class FlowSummary(ContractModel):
    flow_id: str  # N000001 — istek sırasıyla
    ts_request: float  # koşu başından saniye (events.jsonl ile aynı eksen)
    ts_response: float | None = None
    client_app: str | None = None  # WireGuard/local capture'da süreç adı bilinebilir
    scheme: Literal["http", "https"]
    host: str
    port: int
    method: str
    path: str  # sorgusuz, maskeli
    path_template: str  # /notes/{id}
    query_keys: tuple[str, ...] = ()
    req_headers: dict[str, str] = Field(default_factory=dict)  # küçük harf adlar, maskeli değerler
    req_body_size: int = 0
    req_body_sha256: str | None = None
    req_body_excerpt: str | None = None  # en fazla 4 KB, maskeli; ikili gövdede None
    status: int | None = None  # None → yanıt alınamadı (bkz. error)
    resp_headers: dict[str, str] = Field(default_factory=dict)
    resp_body_size: int = 0
    resp_body_sha256: str | None = None
    resp_body_excerpt: str | None = None
    error: str | None = None  # bağlantı koptu, sunucuya ulaşılamadı, yanıt tamamlanmadı...
    tls_error: str | None = None  # sunucuyla TLS kurulamadı (istemcinin reddi: technical/tls_failed_client)
    chaos_rule_id: str | None = None  # (A14) bu akışa uygulanan kaos kuralı
    canaries: tuple[FlowCanary, ...] = ()

    @property
    def content_type(self) -> str:
        return media_type(self.resp_headers.get("content-type", ""))


def media_type(content_type: str) -> str:
    """`application/json; charset=utf-8` → `application/json`."""
    return content_type.split(";", 1)[0].strip().lower()
