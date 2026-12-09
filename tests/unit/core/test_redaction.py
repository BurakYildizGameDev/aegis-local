from __future__ import annotations

import json

from aegis.core.config import RunConfig
from aegis.core.redaction import TOKEN_RE, Redactor, redaction_token

DEFAULT_PATTERNS = RunConfig().redaction.patterns


def test_secret_values_are_masked_with_stable_token() -> None:
    r = Redactor(secrets=["hunter2-secret"])
    out = r.redact("login hunter2-secret ok hunter2-secret")
    assert "hunter2-secret" not in out
    assert out.count(redaction_token("hunter2-secret")) == 2


def test_idempotent() -> None:
    r = Redactor(DEFAULT_PATTERNS, secrets=["s3cr3t-value"])
    text = 'Authorization: Bearer abc.DEF-123 {"password": "pw1234", "x": "s3cr3t-value"}'
    once = r.redact(text)
    assert r.redact(once) == once
    assert r.redact_obj(r.redact_obj({"token": "t0k3n", "m": once})) == r.redact_obj(
        {"token": "t0k3n", "m": once}
    )


def test_json_body_password_field() -> None:
    body = json.dumps({"username": "ayse", "password": "Parola!123", "remember": True})
    out = Redactor(DEFAULT_PATTERNS).redact(body)
    assert "Parola!123" not in out
    assert '"username": "ayse"' in out  # yalnızca değer maskelenir
    assert json.loads(out)["password"] == redaction_token("Parola!123")


def test_bearer_token() -> None:
    out = Redactor(DEFAULT_PATTERNS).redact("Authorization: Bearer eyJhbGciOi.eyJzdWIi.sig_-x")
    assert "eyJhbGciOi" not in out
    assert out.startswith("Authorization: Bearer ***REDACTED:")


def test_pattern_without_secret_group_masks_whole_match() -> None:
    r = Redactor([r"AKIA[0-9A-Z]{16}"])
    out = r.redact("key=AKIAABCDEFGHIJKLMNOP end")
    assert out == f"key={redaction_token('AKIAABCDEFGHIJKLMNOP')} end"
    assert r.redact(out) == out


def test_short_and_token_like_secrets_ignored() -> None:
    token = redaction_token("x")
    r = Redactor(secrets=["ab", "", token])
    assert r.redact("ab cd") == "ab cd"


def test_longer_secret_wins_over_substring() -> None:
    r = Redactor(secrets=["abcd", "abcdefgh"])
    out = r.redact("abcdefgh")
    assert out == redaction_token("abcdefgh")


def test_redact_obj_nested_and_sensitive_keys() -> None:
    r = Redactor(DEFAULT_PATTERNS, secrets=["my-secret-1"])
    obj = {
        "headers": {"Authorization": "Basic Zm9vOmJhcg==", "Cookie": "", "Accept": "json"},
        "list": ["my-secret-1", 5, None],
        "tuple": ("my-secret-1",),
        "n": 3,
    }
    out = r.redact_obj(obj)
    assert out["headers"]["Authorization"] == redaction_token("Basic Zm9vOmJhcg==")
    assert out["headers"]["Cookie"] == ""
    assert out["headers"]["Accept"] == "json"
    assert out["list"][1:] == [5, None]
    assert TOKEN_RE.fullmatch(out["list"][0])
    assert TOKEN_RE.fullmatch(out["tuple"][0])
    assert out["n"] == 3


def test_empty_secret_group_left_alone() -> None:
    assert Redactor(DEFAULT_PATTERNS).redact('{"password": ""}') == '{"password": ""}'


def test_secret_inside_existing_token_hash_is_left_alone() -> None:
    # A1 gözden geçirmesinde bulundu: kısa sır, önceki maskenin hash'inde geçince maskeyi bozuyordu.
    token = redaction_token("parola-1")
    inner = token[12:16]
    r = Redactor(secrets=[inner])
    assert r.redact(token) == token
    assert r.redact(f"x {inner} {token}") == f"x {redaction_token(inner)} {token}"


def test_secret_inside_token_created_in_same_pass() -> None:
    long_secret = "parola-uzun-1"
    inner = redaction_token(long_secret)[12:16]
    r = Redactor(secrets=[long_secret, inner])
    assert r.redact(long_secret) == redaction_token(long_secret)


def test_pattern_does_not_match_inside_tokens() -> None:
    r = Redactor([r"[0-9a-f]{8}"], secrets=["gizli-deger"])
    once = r.redact("gizli-deger deadbeef")
    assert once == f"{redaction_token('gizli-deger')} {redaction_token('deadbeef')}"
    assert r.redact(once) == once
