"""Ağ maskelemesi ve canary arama (A13.1, ADR 0007)."""

from __future__ import annotations

import json

import pytest

from aegis.core.config import RunConfig
from aegis.core.network import FlowCanary
from aegis.core.redaction import TOKEN_RE, redaction_token
from aegis.network.masking import EXCERPT_BYTES, FlowMasker, is_sensitive_key

SECRET = "Cok-Gizli-42"
CANARY = "AGC-7f3a91-0042-x9"
PASSWORD_CANARY = "Agc!7f3a91-0043-k2"
JSON = "application/json"
FORM = "application/x-www-form-urlencoded"


@pytest.fixture
def masker() -> FlowMasker:
    return FlowMasker(RunConfig().redaction.patterns)


@pytest.mark.parametrize(
    "name",
    [
        "password",
        "newPassword",
        "password_confirm",
        "access_token",
        "refreshToken",
        "X-Api-Key",
        "client_secret",
        "pin",
        "otp",
        "sessionId",
        "Set-Cookie",
        "jwt",
    ],
)
def test_sensitive_keys(name: str) -> None:
    assert is_sensitive_key(name)


@pytest.mark.parametrize("name", ["title", "email", "shipping", "spinner", "token_type", "passenger", "id"])
def test_ordinary_keys(name: str) -> None:
    assert not is_sensitive_key(name)


# ---------------------------------------------------------------- başlıklar
def test_headers_are_masked_but_stay_readable(masker: FlowMasker) -> None:
    masked = masker.headers(
        [
            ("Authorization", f"Bearer {SECRET}"),
            ("Cookie", f"lang=tr; session={SECRET}"),
            ("X-Api-Key", SECRET),
            ("Referer", f"https://x.test/a?token={SECRET}&page=2"),
            ("Accept", "a"),
            ("Accept", "b"),
        ]
    )
    token = redaction_token(SECRET)
    assert masked["authorization"] == f"Bearer {token}"
    assert masked["cookie"] == f"lang={redaction_token('tr')}; session={token}"
    assert masked["x-api-key"] == token
    assert masked["referer"] == f"https://x.test/a?token={token}&page=2"
    assert masked["accept"] == "a, b"


def test_set_cookie_keeps_attributes(masker: FlowMasker) -> None:
    masked = masker.headers(
        [("Set-Cookie", f"sid={SECRET}; Path=/; HttpOnly"), ("Set-Cookie", "theme=dark; Secure")]
    )
    first, second = masked["set-cookie"].split("\n")
    assert first == f"sid={redaction_token(SECRET)}; Path=/; HttpOnly"
    assert second.endswith("; Secure")


def test_authorization_without_scheme(masker: FlowMasker) -> None:
    assert masker.headers([("authorization", SECRET)]) == {"authorization": redaction_token(SECRET)}


# ---------------------------------------------------------------- gövdeler
@pytest.mark.parametrize(
    ("body", "content_type"),
    [
        (json.dumps({"email": "a@b.c", "password": SECRET}), JSON),
        (json.dumps({"user": {"credentials": [SECRET]}}), JSON),
        (json.dumps({"password": SECRET}), "text/plain"),  # yanlış içerik türü
        (f'{{"email": "a", "password": "{SECRET}", ', JSON),  # bozuk JSON
        (f'{{"password": "{SECRET}', JSON),  # yarıda kesilmiş
        (f"email=a%40b.c&password={SECRET}", FORM),
        (f"email=a&password={SECRET}", "text/plain"),
        (
            f'--b\r\nContent-Disposition: form-data; name="password"\r\n\r\n{SECRET}\r\n--b--\r\n',
            "multipart/form-data; boundary=b",
        ),
        (f"giden: Bearer {SECRET}", "text/plain"),
    ],
)
def test_body_secret_never_survives(masker: FlowMasker, body: str, content_type: str) -> None:
    excerpt = masker.excerpt(body.encode(), content_type)
    assert excerpt is not None
    assert SECRET not in excerpt
    assert TOKEN_RE.search(excerpt)


def test_ordinary_values_stay(masker: FlowMasker) -> None:
    body = json.dumps({"title": "Alışveriş", "n": 3, "ok": True, "x": None}).encode()
    assert json.loads(masker.excerpt(body, JSON) or "") == {
        "title": "Alışveriş",
        "n": 3,
        "ok": True,
        "x": None,
    }


def test_numeric_secret_is_masked(masker: FlowMasker) -> None:
    assert "1234" not in (masker.excerpt(b'{"pin": 1234}', JSON) or "").replace(redaction_token("1234"), "")
    assert "987654" not in (masker.excerpt(b'{"otp": 987654, ', JSON) or "").replace(
        redaction_token("987654"), ""
    )


@pytest.mark.parametrize("padding", range(EXCERPT_BYTES - 60, EXCERPT_BYTES, 7))
def test_secret_on_excerpt_boundary(masker: FlowMasker, padding: int) -> None:
    """Önce maskele, sonra kes: sınırdaki parolanın başı (ya da yarım maske) kalmamalı."""
    excerpt = masker.excerpt(json.dumps({"a": "x" * padding, "password": SECRET}).encode(), JSON) or ""
    assert len(excerpt.encode()) <= EXCERPT_BYTES
    assert "Cok-" not in excerpt
    assert not TOKEN_RE.sub("", excerpt).count("***REDACTED")


def test_truncation_does_not_split_characters(masker: FlowMasker) -> None:
    excerpt = masker.excerpt(("ş" * 5000).encode(), "text/plain") or ""
    assert excerpt.endswith("…")
    assert "�" not in excerpt


def test_binary_and_empty_bodies_have_no_excerpt(masker: FlowMasker) -> None:
    assert masker.excerpt(b"", JSON) is None
    assert masker.excerpt(b"\x89PNG\0\0", "") is None
    assert masker.excerpt(b"abc", "image/png") is None


def test_unknown_charset_and_bom(masker: FlowMasker) -> None:
    assert masker.excerpt("ğ".encode(), "text/plain; charset=yok-boyle") == "ğ"
    assert masker.excerpt("﻿{}".encode(), JSON) == "{}"
    assert masker.excerpt("ğ".encode("iso-8859-9"), "text/plain; charset=iso-8859-9") == "ğ"


# ---------------------------------------------------------------- öğrenilen sırlar
def test_learned_token_is_masked_everywhere(masker: FlowMasker) -> None:
    masker.learn([SECRET])
    assert SECRET not in masker.path(f"/ws/{SECRET}")
    assert SECRET not in (masker.excerpt(json.dumps({"note": f"x {SECRET}"}).encode(), JSON) or "")


def test_percent_encoded_secret_in_path(masker: FlowMasker) -> None:
    masker.learn(["gizli parola"])
    assert "gizli" not in masker.path("/x/gizli%20parola")


def test_learned_secrets_are_bounded_but_watched_ones_stay() -> None:
    masker = FlowMasker()
    masker.watch([SECRET])
    masker.learn(f"token-{i:05d}" for i in range(600))
    assert masker.redact(SECRET) == redaction_token(SECRET)
    assert masker.redact("token-00000") == "token-00000"  # en eskisi düştü
    assert masker.redact("token-00599") != "token-00599"


# ---------------------------------------------------------------- canary arama
def find(masker: FlowMasker, **kw: object) -> set[tuple[str, str, str | None]]:
    base: dict[str, object] = {
        "path": "/",
        "query": [],
        "req_headers": [],
        "req_body": b"",
        "resp_headers": [],
        "resp_body": b"",
    }
    hits: tuple[FlowCanary, ...] = masker.find_canaries(**{**base, **kw})  # type: ignore[arg-type]
    return {(h.canary, h.part, h.name) for h in hits}


def test_canary_location_is_reported(masker: FlowMasker) -> None:
    assert find(masker, path=f"/s/{CANARY}") == {(CANARY, "request_url", None)}
    assert find(masker, query=[("q", CANARY)]) == {(CANARY, "request_url", "q")}
    assert find(masker, req_headers=[("X-Id", CANARY)]) == {(CANARY, "request_header", "x-id")}
    assert find(masker, resp_headers=[("Location", f"/{CANARY}")]) == {
        (CANARY, "response_header", "location")
    }


@pytest.mark.parametrize(
    ("body", "content_type", "name"),
    [
        (json.dumps({"user": {"password": PASSWORD_CANARY}}), JSON, "password"),
        ('{"password": "\\u0041gc!7f3a91-0043-k2"}', JSON, "password"),  # JSON kaçışı
        ("a=1&password=Agc%217f3a91-0043-k2", FORM, "password"),
        (
            f'--b\r\nContent-Disposition: form-data; name="password"\r\n\r\n{PASSWORD_CANARY}\r\n--b--',
            "multipart/form-data; boundary=b",
            "password",
        ),
        (f"<p>{PASSWORD_CANARY}</p>", "text/html", None),
        (f"\x08\x01\0\x12{PASSWORD_CANARY}", "application/x-protobuf", None),
    ],
)
def test_canary_in_body(masker: FlowMasker, body: str, content_type: str, name: str | None) -> None:
    expected = {(PASSWORD_CANARY, "request_body", name)}
    assert find(masker, req_body=body.encode(), req_content_type=content_type) == expected
    expected = {(PASSWORD_CANARY, "response_body", name)}
    assert find(masker, resp_body=body.encode(), resp_content_type=content_type) == expected


def test_canary_beyond_excerpt_is_found(masker: FlowMasker) -> None:
    body = json.dumps({"pad": "x" * 10_000, "title": CANARY}).encode()
    assert CANARY not in (masker.excerpt(body, JSON) or "")
    assert find(masker, req_body=body, req_content_type=JSON) == {(CANARY, "request_body", "title")}


def test_watched_secret_is_reported_as_token(masker: FlowMasker) -> None:
    masker.watch([SECRET, CANARY, "ab"])  # canary biçiminden tanınır; çok kısa değer alınmaz
    body = json.dumps({"pw": SECRET, "t": CANARY}).encode()
    assert find(masker, req_body=body, req_content_type=JSON) == {
        (redaction_token(SECRET), "request_body", "pw"),
        (CANARY, "request_body", "t"),
    }


def test_no_canary(masker: FlowMasker) -> None:
    assert find(masker, path="/notes/1", req_body=b'{"a": 1}', resp_body=b"AGC-nope") == set()
