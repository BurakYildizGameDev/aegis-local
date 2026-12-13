"""Ağ trafiğinin maskelenmesi ve canary arama — TDD-2 §5 kural 7, ADR 0007.

Kural sırası önemlidir: gövde önce yapısıyla (JSON/form/multipart) maskelenir, SONRA kısaltılır. Tersi
yapılsaydı 4 KB sınırına denk gelen bir parolanın başı maskelenmeden kalırdı.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Iterator, Mapping, Sequence
from typing import Any
from urllib.parse import parse_qsl, quote_plus, unquote, unquote_plus

from aegis.core.canary import CANARY_RE
from aegis.core.network import FlowCanary, FlowPart, FlowReflection, media_type
from aegis.core.redaction import MIN_SECRET_LENGTH, TOKEN_RE, Redactor, redaction_token

EXCERPT_BYTES = 4096
PARSE_LIMIT = 2 * 1024 * 1024  # bundan büyük gövde yapısal olarak ayrıştırılmaz
FALLBACK_WINDOW = 64 * 1024  # ayrıştırılamayan gövdede maskelenip kısaltılan baş kısım
MAX_LEARNED_SECRETS = 500
QUERY_MAX = 2048
REFLECTION_MIN = 4
REFLECTION_MAX = 2000
REFLECTION_SHOWN = 200
_HTML_TYPES = frozenset({"text/html", "application/xhtml+xml", "image/svg+xml"})

_SENSITIVE_EXACT = frozenset(
    {"pwd", "pin", "otp", "cvv", "cvc", "apikey", "jwt", "authorization", "cookie", "setcookie"}
    | {"session", "sid", "connectsid", "credential", "credentials"}
)
_SENSITIVE_PART = ("password", "passwd", "passphrase", "secret", "privatekey", "apikey")
_JSON_PAIR = re.compile(r'"(?P<key>[^"\\]{1,80})"\s*:\s*(?:"(?P<text>(?:[^"\\]|\\.)*)"?|(?P<num>-?[\d.]+))')
_FORM_PAIR = re.compile(r"(?P<key>[\w.\-\[\]]{1,80})=(?P<value>[^&\s]+)")
_MULTIPART_FIELD = re.compile(
    r'(?P<head>name="(?P<key>[^"]{1,80})"(?!; *filename)[^\r\n]*(?:\r?\n[^\r\n]+)*\r?\n\r?\n)'
    r"(?P<value>.*?)(?=\r?\n--|\Z)",
    re.DOTALL,
)
_COOKIE_ATTRS = frozenset(
    {"path", "domain", "expires", "max-age", "samesite", "secure", "httponly", "priority", "partitioned"}
)


def is_sensitive_key(name: str) -> bool:
    """`password`, `newPassword`, `access_token`, `X-Api-Key`... (ayraç ve büyük/küçük harf duyarsız)."""
    key = re.sub(r"[^a-z0-9]", "", name.lower())
    if key in _SENSITIVE_EXACT or key.endswith(("token", "sessionid", "sessid")):
        return True
    return any(part in key for part in _SENSITIVE_PART)


def _mask(value: str) -> str:
    return value if not value or TOKEN_RE.fullmatch(value) else redaction_token(value)


def decode_text(body: bytes, content_type: str = "") -> str:
    match = re.search(r"charset=[\"']?([\w.:-]+)", content_type, re.IGNORECASE)
    try:
        return body.decode(match.group(1) if match else "utf-8", errors="replace")
    except LookupError:
        return body.decode("utf-8", errors="replace")


def is_binary(body: bytes, content_type: str = "") -> bool:
    media = media_type(content_type)
    if media.startswith(("image/", "audio/", "video/", "font/")) and media != "image/svg+xml":
        return True
    return b"\0" in body[:1024]


def parse_json(body: bytes, content_type: str = "") -> Any | None:
    """JSON nesnesi/dizisi ya da None. İçerik türüne güvenilmez: gövde `{`/`[` ile başlıyorsa denenir."""
    if len(body) > PARSE_LIMIT or body[:64].lstrip(b"\xef\xbb\xbf \t\r\n")[:1] not in (b"{", b"["):
        return None
    try:
        return json.loads(decode_text(body, content_type).lstrip("\ufeff"))
    except (ValueError, RecursionError):
        return None


def parse_form(body: bytes, content_type: str) -> list[tuple[str, str]] | None:
    if media_type(content_type) != "application/x-www-form-urlencoded" or len(body) > PARSE_LIMIT:
        return None
    try:
        return parse_qsl(decode_text(body, content_type), keep_blank_values=True, max_num_fields=2000)
    except ValueError:
        return None


class FlowMasker:
    """Koşunun maskeleme kuralları + koşu sırasında öğrenilen sırlar (yakalanan token'lar)."""

    def __init__(self, patterns: Sequence[str] = (), secrets: Iterable[str] = ()) -> None:
        self._patterns = tuple(patterns)
        self._secrets: dict[str, None] = {}  # sıralı küme
        self._watched: dict[str, None] = {}  # canary gibi aranan sırlar (setup flow parolası)
        self._redactor = Redactor(self._patterns)
        self.learn(secrets)

    # ---- sırlar
    def learn(self, secrets: Iterable[str]) -> None:
        """Yakalanan kimlik materyali: aynı değer başka bir akışta (ör. yolda) geçerse de maskelenir."""
        new = [
            s
            for s in secrets
            if len(s) >= MIN_SECRET_LENGTH and s not in self._secrets and not TOKEN_RE.fullmatch(s)
        ]
        if not new:
            return
        self._secrets.update(dict.fromkeys(new))
        while len(self._secrets) > MAX_LEARNED_SECRETS:  # uzun koşuda dönen token'lar: en eskisi düşer
            oldest = next((s for s in self._secrets if s not in self._watched), None)
            if oldest is None:
                break
            del self._secrets[oldest]
        self._redactor = Redactor(self._patterns, self._secrets)

    def watch(self, values: Iterable[str]) -> None:
        """İzlenen değerler (ADR 0017). Canary'ler biçimlerinden tanınır; kalanlar sırdır, hem aranır
        hem maskelenir."""
        secrets = [v for v in values if len(v) >= MIN_SECRET_LENGTH and not CANARY_RE.fullmatch(v)]
        self._watched.update(dict.fromkeys(secrets))
        self.learn(secrets)

    def redact(self, text: str) -> str:
        return self._redactor.redact(text)

    # ---- maskeleme
    def path(self, path: str) -> str:
        masked = self.redact(path)
        decoded = unquote(masked)
        return masked if self.redact(decoded) == decoded else self.redact(decoded)

    def query(self, pairs: Sequence[tuple[str, str]]) -> str | None:
        if not pairs:
            return None
        return self._form_text(pairs)[:QUERY_MAX]

    def _form_text(self, pairs: Iterable[tuple[str, str]]) -> str:
        masked = ((self.redact(k), _mask(v) if is_sensitive_key(k) else self.redact(v)) for k, v in pairs)
        return "&".join(f"{quote_plus(k)}={quote_plus(v, safe='*:')}" for k, v in masked)

    def headers(self, headers: Iterable[tuple[str, str]]) -> dict[str, str]:
        """Adlar küçük harf; yinelenen başlıklar birleştirilir (Set-Cookie satır satır)."""
        out: dict[str, str] = {}
        for raw_name, raw_value in headers:
            name = raw_name.lower()
            value = self._header_value(name, raw_value)
            if name in out:
                out[name] += ("\n" if name == "set-cookie" else ", ") + value
            else:
                out[name] = value
        return out

    def _header_value(self, name: str, value: str) -> str:
        if name in {"authorization", "proxy-authorization"}:
            scheme, sep, rest = value.partition(" ")
            return f"{scheme} {_mask(rest)}" if sep and rest else _mask(value)
        if name == "cookie":
            return "; ".join(f"{k}={_mask(v)}" if v else k for k, v in cookie_pairs(value))
        if name == "set-cookie":
            first, sep, attrs = value.partition(";")
            key, eq, cookie = first.partition("=")
            return f"{key.strip()}{eq}{_mask(cookie.strip())}{sep}{self.redact(attrs)}"
        return _mask(value) if is_sensitive_key(name) else self.redact(self._url_params(value))

    def _url_params(self, value: str) -> str:
        """Referer/Location gibi başlıklardaki `?token=...`."""
        return _FORM_PAIR.sub(self._form_match, value) if "=" in value else value

    def excerpt(self, body: bytes, content_type: str = "") -> str | None:
        """Maskelenmiş, en fazla 4 KB gövde kesiti; boş ya da ikili gövdede None."""
        if not body or is_binary(body, content_type):
            return None
        data = parse_json(body, content_type)
        form = None if data is not None else parse_form(body, content_type)
        if data is not None:
            text = json.dumps(self.json(data), ensure_ascii=False, separators=(",", ":"))
        elif form is not None:
            text = self._form_text(form)
        else:
            text = self._unstructured(body, content_type)
        return _truncate(text)

    def json(self, node: Any, sensitive: bool = False) -> Any:
        if isinstance(node, dict):
            return {self.redact(k): self.json(v, sensitive or is_sensitive_key(k)) for k, v in node.items()}
        if isinstance(node, list):
            return [self.json(v, sensitive) for v in node]
        if sensitive and node is not None and not isinstance(node, bool):
            return _mask(str(node))
        return self.redact(node) if isinstance(node, str) else node

    def _unstructured(self, body: bytes, content_type: str) -> str:
        """Bozuk JSON, multipart, düz metin: alan adı tanınan değerler desenle maskelenir."""
        text = decode_text(body[:FALLBACK_WINDOW], content_type)
        if "multipart/" in content_type.lower():
            text = _MULTIPART_FIELD.sub(
                lambda m: m["head"] + (_mask(m["value"]) if is_sensitive_key(m["key"]) else m["value"]), text
            )
        text = _JSON_PAIR.sub(self._json_match, text)
        text = _FORM_PAIR.sub(self._form_match, text)
        return self.redact(text)

    @staticmethod
    def _json_match(match: re.Match[str]) -> str:
        group = "text" if match["text"] is not None else "num"
        value = match[group]
        if not value or not is_sensitive_key(match["key"]):
            return match.group(0)
        start, end = (p - match.start() for p in match.span(group))
        whole = match.group(0)
        return whole[:start] + _mask(value) + whole[end:]

    @staticmethod
    def _form_match(match: re.Match[str]) -> str:
        if not is_sensitive_key(match["key"]):
            return match.group(0)
        return f"{match['key']}={_mask(match['value'])}"

    # ---- canary arama
    def find_canaries(
        self,
        *,
        path: str,
        query: Sequence[tuple[str, str]],
        req_headers: Sequence[tuple[str, str]],
        req_body: bytes,
        resp_headers: Sequence[tuple[str, str]],
        resp_body: bytes,
        req_content_type: str = "",
        resp_content_type: str = "",
    ) -> tuple[FlowCanary, ...]:
        found: dict[tuple[str, str, str | None], FlowCanary] = {}

        def scan(part: FlowPart, name: str | None, text: str) -> None:
            for value in self._values_in(text):
                found.setdefault((value, part, name), FlowCanary(canary=value, part=part, name=name))

        scan("request_url", None, path)
        for key, value in query:
            scan("request_url", key, value)
        for name, value in req_headers:
            scan("request_header", name.lower(), value)
        for field, text in self._body_fields(req_body, req_content_type):
            scan("request_body", field, text)
        for name, value in resp_headers:
            scan("response_header", name.lower(), value)
        for field, text in self._body_fields(resp_body, resp_content_type):
            scan("response_body", field, text)
        return tuple(found.values())

    # ---- yansıma
    def find_reflections(
        self,
        *,
        query: Sequence[tuple[str, str]],
        req_body: bytes,
        req_content_type: str,
        resp_body: bytes,
        resp_content_type: str,
    ) -> tuple[FlowReflection, ...]:
        """`<` içeren istek değerlerinden HTML yanıtında olduğu gibi görülenler. Tüm gövdeye bakılır: yansıma
        çoğu sayfada ilk 4 KB'tan sonradır."""
        if not resp_body or media_type(resp_content_type) not in _HTML_TYPES:
            return ()
        inputs: list[tuple[FlowPart, str | None, str]] = [("request_url", k, v) for k, v in query]
        data = parse_json(req_body, req_content_type)
        fields = _json_strings(data) if data is not None else (parse_form(req_body, req_content_type) or ())
        inputs += [("request_body", name, value) for name, value in fields]
        wanted = [i for i in inputs if "<" in i[2] and REFLECTION_MIN <= len(i[2]) <= REFLECTION_MAX]
        if not wanted:
            return ()
        page = decode_text(resp_body[:PARSE_LIMIT], resp_content_type)
        found: dict[tuple[str, str | None], FlowReflection] = {}
        for part, name, value in wanted:
            if value in page:
                shown = _mask(value) if name and is_sensitive_key(name) else self.redact(value)
                hit = FlowReflection(part=part, name=name, value=shown[:REFLECTION_SHOWN])
                found.setdefault((part, name), hit)
        return tuple(found.values())

    def _values_in(self, text: str) -> Iterator[str]:
        variants = [text]
        if "%" in text or "+" in text:
            variants.append(unquote_plus(text))
        seen: set[str] = set()
        for variant in variants:
            for match in CANARY_RE.finditer(variant):
                seen.add(match.group())
            for secret in self._watched:
                if secret in variant:
                    seen.add(redaction_token(secret))
        yield from sorted(seen)

    def _body_fields(self, body: bytes, content_type: str) -> Iterator[tuple[str | None, str]]:
        """Gövdenin alan adıyla metinleri. Önce tüm gövdeye bakılır; eşleşme yoksa alanlara inilmez."""
        if not body:
            return
        whole = decode_text(body[:PARSE_LIMIT], content_type)
        data = parse_json(body, content_type)
        if data is not None:
            # JSON kaçışı (\u0041, \/) canary'yi ham metinde gizleyebilir: ayrıştırılmış değerlere bakılır.
            yield from _json_strings(data)
            return
        if not any(True for _ in self._values_in(whole)):
            return
        form = parse_form(body, content_type)
        if form is not None:
            yield from form
        elif "multipart/" in content_type.lower():
            for match in _MULTIPART_FIELD.finditer(whole):
                yield match["key"], match["value"]
        else:
            yield None, whole


def _json_strings(data: Any) -> Iterator[tuple[str | None, str]]:
    stack: list[tuple[str | None, Any]] = [(None, data)]
    while stack:
        name, node = stack.pop()
        if isinstance(node, Mapping):
            for key, value in node.items():
                yield str(key), str(key)  # canary anahtar adında da olabilir
                stack.append((str(key), value))
        elif isinstance(node, list):
            stack.extend((name, value) for value in node)
        elif isinstance(node, str):
            yield name, node


def cookie_pairs(header: str) -> list[tuple[str, str]]:
    """`Cookie: a=1; b=2` → [("a","1"), ("b","2")]."""
    pairs = []
    for part in header.split(";"):
        key, _, value = part.strip().partition("=")
        if key:
            pairs.append((key, value.strip()))
    return pairs


def set_cookie_pair(header: str) -> tuple[str, str] | None:
    key, sep, value = header.partition(";")[0].partition("=")
    name = key.strip()
    if not sep or not name or name.lower() in _COOKIE_ATTRS:
        return None
    return name, value.strip()


def _truncate(text: str) -> str:
    raw = text.encode("utf-8")
    if len(raw) <= EXCERPT_BYTES:
        return text
    head = raw[: EXCERPT_BYTES - 3].decode("utf-8", errors="ignore")
    cut = head.rfind("***REDACTED:")
    if cut != -1 and not TOKEN_RE.match(head, cut):
        head = head[:cut]  # yarım kalmış maske belirteci bırakma
    return head + "…"
