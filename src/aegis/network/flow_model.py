"""Ham istek/yanıt → maskelenmiş `FlowRecord` — TDD-1 §14.2, ADR 0007.

`RawFlow` mitmproxy'den bağımsızdır: eklenti (`addon_recorder`) onu mitmproxy akışından doldurur,
buradaki her şey mitmproxy kurulu olmadan test edilir.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterator
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Literal
from urllib.parse import parse_qsl, urlsplit

from pydantic import ValidationError

from aegis.core.network import FlowChaos, FlowSummary
from aegis.network.endpoint_map import template_path
from aegis.network.masking import FlowMasker
from aegis.network.schema_infer import infer_body_schema
from aegis.network.session_store import credential_fields

Headers = tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class RawMessage:
    headers: Headers = ()
    body: bytes | None = b""  # içerik kodlaması açılmış; None → gövde akıtıldı (saklanmadı)
    size: int | None = None  # gövde saklanmadıysa Content-Length'ten

    def header(self, name: str) -> str:
        return next((v for k, v in self.headers if k.lower() == name), "")

    @property
    def content_type(self) -> str:
        return self.header("content-type")

    @property
    def content(self) -> bytes:
        return self.body or b""

    @property
    def body_size(self) -> int:
        return len(self.body) if self.body is not None else (self.size or 0)


@dataclass(frozen=True)
class RawChaos:
    """Kaos uygulanan akışta sunucunun özgün yanıtı (maskesiz)."""

    rule_id: str
    effect: str
    detail: str
    status: int
    field: str | None
    response: RawMessage


@dataclass(frozen=True)
class RawFlow:
    flow_id: str
    raw_id: str  # flows.mitm içindeki kimlik
    ts_request: float
    scheme: str
    host: str
    port: int
    method: str
    target: str  # yol + sorgu
    request: RawMessage = field(default_factory=RawMessage)
    ts_response: float | None = None
    status: int | None = None
    response: RawMessage = field(default_factory=RawMessage)
    error: str | None = None
    tls_error: str | None = None
    chaos: RawChaos | None = None
    mocked: Literal["recording", "missing"] | None = None

    @property
    def served(self) -> RawFlow:
        """Sunucunun gerçekte verdiği yanıtla: token'lar ve API şeması kaosun bozduğu yanıttan okunmaz."""
        if self.chaos is None:
            return self
        return replace(self, status=self.chaos.status, response=self.chaos.response, chaos=None)

    @property
    def path(self) -> str:
        return urlsplit_target(self.target)[0]

    @property
    def query(self) -> list[tuple[str, str]]:
        return parse_qsl(urlsplit_target(self.target)[1], keep_blank_values=True)


class FlowRecord(FlowSummary):
    """`network/flows.jsonl` satırı: özet + gövde şemaları (değer içermez). `openapi.json` yalnızca bu
    dosyadan üretilir; proxy süreci ölse de o ana kadarki kayıtlar yeter."""

    raw_id: str = ""
    req_schema: dict[str, Any] | None = None
    resp_schema: dict[str, Any] | None = None

    def summary(self) -> FlowSummary:
        """`network_flow` olayına giden kısım (şemalar olmadan)."""
        return FlowSummary.model_validate(
            self.model_dump(exclude={"raw_id", "req_schema", "resp_schema"}, mode="python")
        )


def urlsplit_target(target: str) -> tuple[str, str]:
    path, _, query = target.partition("?")
    if "://" in path:  # mutlak biçimli istek satırı
        path = urlsplit(path).path
    return path or "/", query.partition("#")[0]


def build_record(raw: RawFlow, masker: FlowMasker) -> FlowRecord:
    request, response = raw.request, raw.response
    served = raw.served
    query = raw.query
    path = masker.path(raw.path)
    return FlowRecord(
        flow_id=raw.flow_id,
        raw_id=raw.raw_id,
        ts_request=round(raw.ts_request, 3),
        ts_response=round(raw.ts_response, 3) if raw.ts_response is not None else None,
        scheme="https" if raw.scheme == "https" else "http",
        host=raw.host.lower(),
        port=raw.port,
        method=raw.method.upper(),
        path=path,
        path_template=masker.path(template_path(raw.path)),
        query=masker.query(query),
        query_keys=tuple(dict.fromkeys(masker.redact(k) for k, _ in query)),
        req_headers=masker.headers(request.headers),
        req_body_size=request.body_size,
        req_body_sha256=_sha256(request.body),
        req_body_excerpt=masker.excerpt(request.content, request.content_type),
        status=raw.status,
        resp_headers=masker.headers(response.headers),
        resp_body_size=response.body_size,
        resp_body_sha256=_sha256(response.body),
        resp_body_excerpt=masker.excerpt(response.content, response.content_type),
        error=masker.redact(raw.error) if raw.error else None,
        tls_error=masker.redact(raw.tls_error) if raw.tls_error else None,
        chaos=_chaos(raw.chaos, masker),
        mocked=raw.mocked,
        canaries=masker.find_canaries(
            path=raw.path,
            query=query,
            req_headers=request.headers,
            req_body=request.content,
            resp_headers=response.headers,
            resp_body=response.content,
            req_content_type=request.content_type,
            resp_content_type=response.content_type,
        ),
        credentials=credential_fields(served),
        reflections=masker.find_reflections(
            query=query,
            req_body=request.content,
            req_content_type=request.content_type,
            resp_body=response.content,
            resp_content_type=response.content_type,
        ),
        req_schema=infer_body_schema(request.content, request.content_type),
        # API'yi sunucunun özgün yanıtı anlatır, aracın bozduğu değil.
        resp_schema=infer_body_schema(served.response.content, served.response.content_type),
    )


def _chaos(chaos: RawChaos | None, masker: FlowMasker) -> FlowChaos | None:
    if chaos is None:
        return None
    original = chaos.response
    return FlowChaos(
        rule_id=chaos.rule_id,
        effect=chaos.effect,
        field=masker.redact(chaos.field) if chaos.field else None,
        detail=masker.redact(chaos.detail),
        original_status=chaos.status,
        original_body_size=original.body_size,
        original_body_excerpt=masker.excerpt(original.content, original.content_type),
    )


def _sha256(body: bytes | None) -> str | None:
    return hashlib.sha256(body).hexdigest() if body else None


def read_records(path: Path) -> Iterator[FlowRecord]:
    """`flows.jsonl`'ı okur. Proxy süreci yazarken öldürüldüyse son satır yarım kalabilir: atlanır."""
    if not path.is_file():
        return
    with path.open("rb") as fh:
        for number, line in enumerate(fh, 1):
            if not line.strip():
                continue
            try:
                yield FlowRecord.model_validate_json(line)
            except ValidationError as exc:
                if not line.endswith(b"\n"):
                    return
                raise ValueError(f"{path}:{number}: bozuk akış satırı") from exc
