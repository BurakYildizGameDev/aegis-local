"""Hangi istekler yeniden gönderilecek — TDD-1 §14.5, ADR 0008. İstek göndermez.

Girdi `network/flows.jsonl`'dır (maskeli). Kimlik bilgisi taşıyan iki tür istek seçilir:

- **kaynak isteği** (`/notes/{id}`, `?user_id=…`): B ve kimliksiz denenir,
- kimlik bilgisi taşıyan öteki GET'ler (`/admin/stats`): yalnızca kimliksiz denenir. B'nin `/notes` listesini
  alabilmesi hata değildir.

Uygulamanın kimlik göndermediği istekler herkese açıktır, seçilmez.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from urllib.parse import parse_qsl

from aegis.core.canary import CANARY_RE
from aegis.core.network import netloc
from aegis.core.scope import ScopeConfig, ScopeGuard
from aegis.network.endpoint_map import CREDENTIAL_HEADERS, resolve_templates
from aegis.network.flow_model import FlowRecord
from aegis.network.masking import EXCERPT_BYTES, QUERY_MAX, parse_json
from aegis.network.scope_guard import MUTATING, SAFE_METHODS

_PLACEHOLDER = re.compile(r"\{(?:id|uuid|hex|token|email|var)\}")
_ID_KEY = re.compile(r"(?:^|_)(?:id|uuid|guid)$")
_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
# GET olsa da durum değiştirebilir; A'nın oturumunu kapatırsa sonraki bütün karşılaştırmalar boşa gider.
_SIDE_EFFECT = re.compile(
    r"(?:log|sign)[-_]?(?:out|off)|revoke|unsubscribe|delete|remove|deactivate", re.IGNORECASE
)
_ASSET = ("image/", "font/", "audio/", "video/", "text/css", "text/javascript", "application/javascript")
_MASK = "***REDACTED"
_DROPPED_HEADERS = frozenset(
    {"host", "connection", "proxy-connection", "keep-alive", "transfer-encoding", "te", "upgrade", "trailer"}
    | {"content-length", "accept-encoding", "expect", "range", *CREDENTIAL_HEADERS}
    | {"if-none-match", "if-modified-since", "if-match", "if-unmodified-since", "if-range"}
)

SKIP_REASONS = {
    "out_of_scope": "kapsam dışı adres",
    "public": "kimlik bilgisi taşımıyor (herkese açık)",
    "method": "yöntem yeniden gönderilmiyor",
    "failed": "başarılı yanıt almamış",
    "masked": "adresi ya da gövdesi maskeli veya kesik",
    "side_effect": "oturumu kapatabilir ya da veri silebilir",
    "asset": "durağan dosya",
}


@dataclass(frozen=True)
class PlannedRequest:
    method: str
    url: str
    path: str
    flow_id: str
    headers: dict[str, str] = field(default_factory=dict)  # kimlik bilgisi içermez
    body: bytes | None = None
    recorded: bytes = b""  # kayıttaki yanıtın maskeli kesiti (değiştiren yöntemlerde taban çizgisi)
    canary: bool = False  # kayıttaki yanıtta aracın yazdığı bir değer var


@dataclass(frozen=True)
class PlannedEndpoint:
    method: str
    scheme: str
    host: str
    port: int
    path_template: str
    resource: bool
    examples: tuple[PlannedRequest, ...]

    @property
    def label(self) -> str:
        return f"{self.method} {self.scheme}://{netloc(self.host, self.port)}{self.path_template}"

    @property
    def requests(self) -> int:
        """Bir örnek için gönderilecek istek sayısı."""
        return (3 if self.resource else 2) - (self.method in MUTATING)


@dataclass(frozen=True)
class AuthzPlan:
    endpoints: tuple[PlannedEndpoint, ...] = ()
    skipped: dict[str, int] = field(default_factory=dict)  # neden → farklı uç nokta sayısı


def build_plan(records: Sequence[FlowRecord], scope: ScopeConfig, max_examples: int = 3) -> AuthzPlan:
    guard = ScopeGuard(scope)
    mutating = scope.network.active_tests.allow_mutating_methods
    chosen: dict[tuple[str, str, int, str, str, bool], list[PlannedRequest]] = defaultdict(list)
    skipped: dict[tuple[str, ...], str] = {}
    for record, template in zip(records, resolve_templates(records), strict=True):
        key = (record.scheme, record.host, str(record.port), record.method, template)
        reason = _skip(record, guard, mutating)
        resource = is_resource(record, template)
        if reason is None and record.method not in SAFE_METHODS and not resource:
            reason = "method"
        planned = _request(record) if reason is None else None
        if planned is None:
            skipped.setdefault(key, reason or "masked")
            continue
        chosen[(record.scheme, record.host, record.port, record.method, template, resource)].append(planned)
    endpoints = [
        PlannedEndpoint(method, scheme, host, port, template, resource, _pick(found, max_examples))
        for (scheme, host, port, method, template, resource), found in chosen.items()
    ]
    endpoints.sort(key=lambda e: (not e.resource, e.method in MUTATING, e.label))
    tested = {(e.scheme, e.host, str(e.port), e.method, e.path_template) for e in endpoints}
    reasons = Counter(reason for key, reason in skipped.items() if key not in tested)
    return AuthzPlan(tuple(endpoints), dict(sorted(reasons.items())))


def is_resource(record: FlowRecord, template: str) -> bool:
    """İstek belirli bir kaydı gösteriyor mu?"""
    if _PLACEHOLDER.search(template) or any(_is_id(k) for k in record.query_keys):
        return True
    return any(_is_id(k) for k in (record.req_schema or {}).get("properties") or ())


def _is_id(key: str) -> bool:
    return bool(_ID_KEY.search(_CAMEL.sub("_", key).replace("-", "_").lower()))


def _skip(record: FlowRecord, guard: ScopeGuard, mutating: bool) -> str | None:
    if not guard.is_allowed(_url(record)):
        return "out_of_scope"
    if record.method not in SAFE_METHODS and not (mutating and record.method in MUTATING):
        return "method"
    status = record.chaos.original_status if record.chaos is not None else record.status
    if status is None or not 200 <= status < 300 or record.mocked is not None:
        return "failed"
    # `credentials` sorgudaki/gövdedeki token'ı da içerir; o istek maskeli olduğu için sonra elenir.
    if not any(c.part.startswith("request") for c in record.credentials):
        return "public"
    if record.method in SAFE_METHODS and _SIDE_EFFECT.search(record.path):
        return "side_effect"
    if record.content_type.startswith(_ASSET):
        return "asset"
    return None


def _url(record: FlowRecord) -> str:
    query = f"?{record.query}" if record.query else ""
    return f"{record.scheme}://{netloc(record.host, record.port)}{record.path}{query}"


def _request(record: FlowRecord) -> PlannedRequest | None:
    """None: kayıttaki maskeli değerler yüzünden istek aynen kurulamıyor."""
    url = _url(record)
    if _MASK in url or len(record.query or "") >= QUERY_MAX:
        return None
    body: bytes | None = None
    if record.req_body_size:
        body = (record.req_body_excerpt or "").encode("utf-8")
        if not body or _MASK.encode() in body or len(body) >= EXCERPT_BYTES - 3 or parse_json(body) is None:
            return None
    chaos = record.chaos
    answer = (chaos.original_body_excerpt if chaos is not None else record.resp_body_excerpt) or ""
    return PlannedRequest(
        method=record.method,
        url=url,
        path=record.path + (f"?{record.query}" if record.query else ""),
        flow_id=record.flow_id,
        headers={k: v for k, v in record.req_headers.items() if k not in _DROPPED_HEADERS and _MASK not in v},
        body=body,
        recorded=answer.encode("utf-8"),
        canary=bool(CANARY_RE.search(answer)),
    )


def _pick(found: list[PlannedRequest], limit: int) -> tuple[PlannedRequest, ...]:
    """Farklı adresler; önce canary taşıyanlar (kesin kanıt verir), sonra en yenileri (silinmiş olmasın)."""
    latest = {r.url: r for r in sorted(found, key=lambda r: r.flow_id)}
    ordered = sorted(latest.values(), key=lambda r: r.flow_id, reverse=True)
    ordered.sort(key=lambda r: not r.canary)
    return tuple(ordered[:limit])


def query_canaries(request: PlannedRequest) -> set[str]:
    """İstekte zaten yazan değerler: yanıtta görünmeleri kanıt değildir (ör. arama metninin geri dönmesi)."""
    text = request.path + (request.body or b"").decode("utf-8", errors="replace")
    _, _, query = request.path.partition("?")
    text += " ".join(value for _, value in parse_qsl(query, keep_blank_values=True))
    return set(CANARY_RE.findall(text))
