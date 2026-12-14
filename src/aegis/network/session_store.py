"""Kimlik materyali — TDD-1 §14.2 "Kimlik materyali tespiti", TDD-2 §12.

Yakalanan token ve çerezlerin kendisi yalnızca bellekte tutulur (A15'teki yetkilendirme testi için);
diske ve rapora maskeli özet yazılır. `Credential.value` `repr`'de görünmez.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal

from aegis.core.network import FlowCredential, FlowPart
from aegis.core.redaction import redaction_token
from aegis.network.masking import cookie_pairs, is_sensitive_key, parse_form, parse_json, set_cookie_pair

if TYPE_CHECKING:
    from aegis.network.flow_model import RawFlow

CredentialSource = Literal["request_header", "request_cookie", "response_cookie", "response_body"]
MIN_SECRET = 8
MIN_PLAIN_SECRET = 20  # rakamsız değer ancak bu uzunluktan sonra sır sayılır

_CSRF = re.compile(r"csrf|xsrf", re.IGNORECASE)  # kimlik kanıtlamaz
_HEADERS = frozenset({"authorization", "x-api-key", "x-auth-token"})
_TOKEN_FIELDS = frozenset(
    {"accesstoken", "refreshtoken", "idtoken", "authtoken", "sessiontoken", "token", "jwt"}
)


@dataclass(frozen=True)
class Credential:
    source: CredentialSource
    name: str
    value: str = field(repr=False)
    host: str
    port: int
    flow_id: str

    @property
    def secret(self) -> str:
        """Maskelenecek kısım: `Bearer abc` → `abc`."""
        scheme, sep, rest = self.value.partition(" ")
        return rest if self.name == "authorization" and sep and rest and scheme.isalpha() else self.value

    @property
    def worth_learning(self) -> bool:
        """Değer başka yerlerde de maskelensin mi? `consent=accepted` gibi sıradan bir çerez öğrenilseydi
        "accepted" sözcüğü sonraki bütün gövdelerde kaybolurdu."""
        if len(self.secret) < MIN_SECRET:
            return False
        ordinary = not any(c.isdigit() for c in self.secret) and len(self.secret) < MIN_PLAIN_SECRET
        return self.source == "request_header" or not ordinary


def extract_credentials(raw: RawFlow) -> list[Credential]:
    found: list[Credential] = []

    def add(source: CredentialSource, name: str, value: str) -> None:
        if value:
            found.append(Credential(source, name, value, raw.host.lower(), raw.port, raw.flow_id))

    for header, value in raw.request.headers:
        name = header.lower()
        if name in _HEADERS:
            add("request_header", name, value.strip())
        elif name == "cookie":
            for key, cookie in cookie_pairs(value):
                add("request_cookie", key, cookie)
    for header, value in raw.response.headers:
        if header.lower() == "set-cookie" and (pair := set_cookie_pair(value)):
            add("response_cookie", *pair)
    if raw.status is not None and raw.status < 400:
        for key, value in _token_fields(parse_json(raw.response.content, raw.response.content_type)):
            add("response_body", key, value)
    return found


def credential_fields(raw: RawFlow) -> tuple[FlowCredential, ...]:
    """Akışta kimlik bilgisi taşıyan alanların yeri ve adı (değerleri değil)."""
    found: dict[tuple[FlowPart, str], None] = {}

    def add(part: FlowPart, name: str, value: object) -> None:
        present = isinstance(value, str | int | float) and not isinstance(value, bool) and str(value) != ""
        if present and is_sensitive_key(name) and not _CSRF.search(name):
            found[(part, name)] = None

    request = raw.request
    for header, value in request.headers:
        if header.lower() == "cookie":
            for key, cookie in cookie_pairs(value):
                add("request_header", key, cookie)
        else:
            add("request_header", header.lower(), value.strip())
    for key, value in raw.query:
        add("request_url", key, value)
    data = parse_json(request.content, request.content_type)
    if data is not None:
        for key, node in _json_pairs(data):
            add("request_body", key, node)
    else:
        for key, value in parse_form(request.content, request.content_type) or ():
            add("request_body", key, value)
    for credential in extract_credentials(raw):
        if credential.source == "response_body":
            found[("response_body", credential.name)] = None
        elif credential.source == "response_cookie":
            add("response_header", credential.name, credential.value)
    return tuple(FlowCredential(part=part, name=name) for part, name in found)


def _json_pairs(node: Any) -> Iterator[tuple[str, Any]]:
    stack = [node]
    while stack:
        current = stack.pop()
        if isinstance(current, dict):
            for key, value in current.items():
                yield str(key), value
                stack.append(value)
        elif isinstance(current, list):
            stack.extend(current)


def _token_fields(node: Any) -> Iterator[tuple[str, str]]:
    stack = [node]
    while stack:
        current = stack.pop()
        if isinstance(current, dict):
            for key, value in current.items():
                if isinstance(value, str) and re.sub(r"[^a-z0-9]", "", str(key).lower()) in _TOKEN_FIELDS:
                    yield str(key), value
                elif isinstance(value, dict | list):
                    stack.append(value)
        elif isinstance(current, list):
            stack.extend(current)


class SessionStore:
    """Koşuda görülen kimlik materyali; aynı değer bir kez tutulur."""

    def __init__(self) -> None:
        self._items: dict[tuple[str, int, str, str], tuple[Credential, int, str]] = {}

    def add(self, credential: Credential) -> bool:
        """Yeni bir değerse True."""
        key = (credential.host, credential.port, credential.name.lower(), credential.value)
        known = self._items.get(key)
        self._items[key] = (
            known[0] if known else credential,
            (known[1] if known else 0) + 1,
            credential.flow_id,
        )
        return known is None

    def latest(self, host: str, port: int, after: str = "") -> dict[str, Credential]:
        """Hosta en son gönderilen kimlik başlıkları ve çerezleri (ad → değer). `after`: yalnızca bu akıştan
        sonra görülenler."""
        sent = [
            (last, c)
            for c, _, last in self._items.values()
            if c.source != "response_body" and (c.host, c.port) == (host.lower(), port) and last > after
        ]
        return {c.name: c for _, c in sorted(sent, key=lambda item: item[0])}

    def hosts(self) -> tuple[tuple[str, int], ...]:
        return tuple(dict.fromkeys((c.host, c.port) for c, _, _ in self._items.values()))

    def last_flow_id(self) -> str:
        return max((last for _, _, last in self._items.values()), default="")

    def secret_values(self) -> tuple[str, ...]:
        """Maskeleyiciye verilecek değerler."""
        return tuple(dict.fromkeys(c.secret for c, _, _ in self._items.values() if c.worth_learning))

    def masked(self) -> list[dict[str, Any]]:
        """`network/sessions.json`: değer yerine maske belirteci (aynı değer aynı belirteci verir)."""
        return [
            {
                "host": f"{c.host}:{c.port}",
                "source": c.source,
                "name": c.name,
                "value": redaction_token(c.secret),
                "seen": count,
                "first_flow_id": c.flow_id,
                "last_flow_id": last,
            }
            for c, count, last in self._items.values()
        ]

    def __len__(self) -> int:
        return len(self._items)
