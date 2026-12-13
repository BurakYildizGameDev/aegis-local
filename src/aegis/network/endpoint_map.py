"""Yol şablonlama ve uç nokta haritası — TDD-1 §14.2, ADR 0007.

İki aşama vardır:
1. `template_path`: tek yola bakarak segmentleri tanır (`/notes/42` → `/notes/{id}`). Akış anında yapılır.
2. `resolve_templates`: koşunun tüm akışlarına bakarak "aynı konumda 5+ farklı değer" kuralını uygular
   (`/users/ayse`, `/users/ali`... → `/users/{var}`). Kural TDD'dekinden dardır: yalnızca istek ve yanıt
   YAPISI aynı olan komşular birleşir. Yoksa beşten çok uç noktası olan her API'de `/login`, `/notes`,
   `/search`... tek bir `/{var}` olurdu.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from collections.abc import Sequence
from typing import TYPE_CHECKING, Any
from urllib.parse import unquote

from pydantic import Field

from aegis.core.canary import CANARY_RE
from aegis.core.models import ContractModel

if TYPE_CHECKING:
    from aegis.network.flow_model import FlowRecord

VAR_MIN_VALUES = 5
MAX_EXAMPLES = 5
MAX_SEGMENT = 120  # daha uzun segment yol adı değil, veridir (fuzz girdisi)
CREDENTIAL_HEADERS = ("authorization", "cookie", "x-api-key", "x-auth-token")

_ID = re.compile(r"-?\d+")
_UUID = re.compile(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")
_HEX = re.compile(r"[0-9a-fA-F]{16,}")
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}(?:T[\d:.]+Z?)?")
_EMAIL = re.compile(r"[^@\s/]+@[^@\s/]+\.[A-Za-z]{2,}")
_JWT = re.compile(r"[\w-]{10,}\.[\w-]{10,}\.[\w-]*")
_B64URL = re.compile(r"[\w-]{20,}=*")
_WORDY = re.compile(r"[A-Z]?[a-z]+(?:[A-Z][a-z]+)*\d{0,3}|[A-Z]+|[vV]?\d{1,4}")
_EXTENSION = re.compile(r"(?P<stem>.+)\.(?P<ext>[A-Za-z][A-Za-z0-9]{0,4})")


def template_segment(segment: str) -> str:
    """Tek segment; değişken değilse olduğu gibi döner."""
    text = unquote(segment)
    if not text or (text.startswith("{") and text.endswith("}")):
        return segment
    if _ID.fullmatch(text):
        return "{id}"
    if _UUID.fullmatch(text):
        return "{uuid}"
    if _HEX.fullmatch(text):
        return "{hex}"
    if _DATE.fullmatch(text):
        return "{date}"
    if _EMAIL.fullmatch(text):
        return "{email}"
    if CANARY_RE.search(text) or _JWT.fullmatch(text) or _looks_random(text):
        return "{token}"
    if match := _EXTENSION.fullmatch(text):
        stem = template_segment(match["stem"])
        if stem.startswith("{"):
            return f"{stem}.{match['ext']}"
    return "{var}" if len(text) > MAX_SEGMENT else segment


def _looks_random(text: str) -> bool:
    """20+ karakterlik base64-url. `notification-preferences-v2` gibi sözcüklerden oluşan adlar değildir."""
    if not _B64URL.fullmatch(text) or not any(c.isdigit() for c in text):
        return False
    pieces = [p for p in re.split(r"[-_=]", text) if p]
    return not all(_WORDY.fullmatch(p) for p in pieces)


def template_path(path: str) -> str:
    return "/".join(template_segment(s) for s in path.split("/")) or "/"


# ---------------------------------------------------------------- koşu düzeyinde birleştirme
_Key = tuple[str, str, int, str]  # şema, host, port, yöntem


def _shape(records: Sequence[FlowRecord]) -> tuple[Any, ...] | None:
    """İstek + başarılı yanıtın yapısı. Ayırt edici değilse None: birleştirme yapılmaz."""
    responses: set[tuple[str, ...]] = set()
    request: set[str] = set()
    media = ""
    for record in records:
        request.update(f"?{k}" for k in record.query_keys)
        request.update(_schema_keys(record.req_schema))
        if record.status is not None and 200 <= record.status < 300:
            media = media or record.content_type
            if record.resp_schema is not None:
                responses.add(_schema_keys(record.resp_schema))
    keys = tuple(sorted({k for shape in responses for k in shape}))
    if len(keys) >= 2:
        return ("json", keys, tuple(sorted(request)))
    # JSON/HTML'de tek başına tür ayırt edici değil; görsel, yazı tipi gibi dosyalarda yeterli.
    if media and not responses and not media.startswith(("text/html", "application/json")):
        return ("file", media, tuple(sorted(request)))
    return None


def _schema_keys(schema: dict[str, Any] | None) -> tuple[str, ...]:
    if not schema:
        return ()
    if schema.get("type") == "array":
        return tuple(f"[].{k}" for k in _schema_keys(schema.get("items")))
    return tuple(sorted(schema.get("properties") or ()))


def resolve_templates(records: Sequence[FlowRecord]) -> list[str]:
    """Her akışın son şablonu (kayıt sırasıyla)."""
    templates = [r.path_template.split("/") for r in records]
    groups: dict[_Key, list[int]] = defaultdict(list)
    for index, record in enumerate(records):
        groups[(record.scheme, record.host, record.port, record.method)].append(index)
    for indexes in groups.values():
        for position in range(1, max(len(templates[i]) for i in indexes)):
            _merge_position(records, templates, indexes, position)
    return ["/".join(t) or "/" for t in templates]


def _merge_position(
    records: Sequence[FlowRecord], templates: list[list[str]], indexes: list[int], position: int
) -> None:
    """Yolun yalnızca bu konumu farklı olan akışlar arasında, yapısı aynı 5+ değeri `{var}` yapar."""
    siblings: dict[tuple[tuple[str, ...], tuple[str, ...]], dict[str, list[int]]] = defaultdict(
        lambda: defaultdict(list)
    )
    for i in indexes:
        segments = templates[i]
        if len(segments) > position and segments[position] and not segments[position].startswith("{"):
            around = (tuple(segments[:position]), tuple(segments[position + 1 :]))
            siblings[around][segments[position]].append(i)
    for (prefix, _), values in siblings.items():
        by_shape: dict[tuple[Any, ...], list[str]] = defaultdict(list)
        for value, members in values.items():
            shape = _shape([records[i] for i in members])
            if shape is None or (shape[0] == "file" and not any(prefix)):
                continue
            by_shape[shape].append(value)
        for merged in by_shape.values():
            if len(merged) >= VAR_MIN_VALUES:
                for value in merged:
                    for i in values[value]:
                        templates[i][position] = "{var}"


# ---------------------------------------------------------------- harita
class Endpoint(ContractModel):
    scheme: str
    host: str
    port: int
    method: str
    path_template: str
    calls: int
    statuses: dict[str, int] = Field(default_factory=dict)  # "200": 4, "error": 1
    query_keys: tuple[str, ...] = ()
    content_types: tuple[str, ...] = ()  # yanıt türleri
    auth: tuple[str, ...] = ()  # isteklerde görülen kimlik başlıkları (adları)
    mean_ms: float | None = None
    first_flow_id: str
    examples: tuple[str, ...] = ()  # şablona giren farklı yollar (maskeli)


class EndpointMap(ContractModel):
    flows: int = 0
    hosts: dict[str, int] = Field(default_factory=dict)  # "http://127.0.0.1:8000": 12
    endpoints: tuple[Endpoint, ...] = ()


def build_endpoint_map(records: Sequence[FlowRecord]) -> EndpointMap:
    groups: dict[tuple[str, str, int, str, str], list[FlowRecord]] = defaultdict(list)
    for record, template in zip(records, resolve_templates(records), strict=True):
        groups[(record.scheme, record.host, record.port, template, record.method)].append(record)
    hosts = Counter(f"{r.scheme}://{netloc(r.host, r.port)}" for r in records)
    return EndpointMap(
        flows=len(records),
        hosts=dict(sorted(hosts.items(), key=lambda kv: (-kv[1], kv[0]))),
        endpoints=tuple(_endpoint(key, members) for key, members in sorted(groups.items())),
    )


def _endpoint(key: tuple[str, str, int, str, str], records: list[FlowRecord]) -> Endpoint:
    scheme, host, port, template, method = key
    durations = [r.ts_response - r.ts_request for r in records if r.ts_response is not None]
    statuses = Counter(str(r.status) if r.status is not None else "error" for r in records)
    return Endpoint(
        scheme=scheme,
        host=host,
        port=port,
        method=method,
        path_template=template,
        calls=len(records),
        statuses=dict(sorted(statuses.items())),
        query_keys=tuple(sorted({k for r in records for k in r.query_keys})),
        content_types=tuple(sorted({r.content_type for r in records if r.content_type})),
        auth=tuple(h for h in CREDENTIAL_HEADERS if any(h in r.req_headers for r in records)),
        mean_ms=round(1000 * sum(durations) / len(durations), 1) if durations else None,
        first_flow_id=min(r.flow_id for r in records),
        examples=tuple(dict.fromkeys(r.path for r in records))[:MAX_EXAMPLES],
    )


def netloc(host: str, port: int) -> str:
    return f"[{host}]:{port}" if ":" in host else f"{host}:{port}"
