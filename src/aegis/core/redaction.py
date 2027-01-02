"""Gizli bilgi maskeleme — TDD-2 §5 kural 7.

Yapılandırmadaki sırlar (`${env:}` ile çözülen parolalar/token'lar) ve `redaction.patterns` ile
eşleşen değerler `***REDACTED:<sha256[:8]>***` biçiminde maskelenir. Kısaltılmış hash, aynı sırrın
farklı yerlerde göründüğünü değeri açmadan ilişkilendirmeye yarar.

Maskeleme idempotenttir: maskelenmiş metin tekrar maskelendiğinde değişmez.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable, Iterable, Sequence
from functools import partial
from typing import Any

TOKEN_RE = re.compile(r"\*\*\*REDACTED:[0-9a-f]{8}\*\*\*")
MIN_SECRET_LENGTH = 4  # daha kısa "sırlar" her yerde eşleşip metni bozar; yok sayılır

PLACEHOLDER = "{canary}"  # `fuzz.valid_values` yer tutucusu; sır değildir, maskelenirse replay onu kaybeder

SENSITIVE_KEYS = frozenset(
    {
        "password",
        "passwd",
        "pwd",
        "secret",
        "token",
        "access_token",
        "refresh_token",
        "id_token",
        "api_key",
        "apikey",
        "authorization",
        "cookie",
        "set-cookie",
        "x-api-key",
        "x-auth-token",
    }
)


def redaction_token(value: str) -> str:
    return f"***REDACTED:{hashlib.sha256(value.encode()).hexdigest()[:8]}***"


def _outside_tokens(text: str, fn: Callable[[str], str]) -> str:
    """`fn`'i yalnızca maske olmayan parçalara uygular."""
    parts: list[str] = []
    last = 0
    for token in TOKEN_RE.finditer(text):
        parts.append(fn(text[last : token.start()]) if token.start() > last else "")
        parts.append(token.group(0))
        last = token.end()
    parts.append(fn(text[last:]) if last < len(text) else "")
    return "".join(parts)


class Redactor:
    def __init__(self, patterns: Sequence[str] = (), secrets: Iterable[str] = ()) -> None:
        self._patterns = [re.compile(p) for p in patterns]
        unique = {s for s in secrets if len(s) >= MIN_SECRET_LENGTH and not TOKEN_RE.fullmatch(s)}
        # Tek alternasyon, uzun sırlar önce: biri diğerinin alt dizesiyse kısmi maskeleme olmaz ve
        # tek geçişte yapıldığı için yeni üretilen maske bir sonraki sır tarafından taranmaz.
        ordered = sorted(unique, key=lambda s: (-len(s), s))
        self._secret_re = re.compile("|".join(re.escape(s) for s in ordered)) if ordered else None

    def redact(self, text: str) -> str:
        # Var olan maskeler (***REDACTED:xxxxxxxx***) hiçbir adımda taranmaz; yalnızca aralarındaki
        # parçalar işlenir. Aksi halde hash'in içinde geçen kısa bir sır maskeyi bozardı.
        if self._secret_re is not None:
            secret_re = self._secret_re
            text = _outside_tokens(text, lambda s: secret_re.sub(lambda m: redaction_token(m.group(0)), s))
        for pattern in self._patterns:
            text = _outside_tokens(text, partial(pattern.sub, self._replace_match))
        return text

    @staticmethod
    def _replace_match(match: re.Match[str]) -> str:
        if "secret" in match.re.groupindex and match.group("secret") is not None:
            value = match.group("secret")
            if not value or TOKEN_RE.fullmatch(value):
                return match.group(0)
            start, end = match.span("secret")
            offset = match.start()
            whole = match.group(0)
            return whole[: start - offset] + redaction_token(value) + whole[end - offset :]
        whole = match.group(0)
        if TOKEN_RE.fullmatch(whole):
            return whole
        return redaction_token(whole)

    def redact_obj(self, obj: Any) -> Any:
        """Sözlük/liste/demet içindeki tüm metinleri maskeler; hassas anahtarların değerini tamamen gizler."""
        if isinstance(obj, str):
            return self.redact(obj)
        if isinstance(obj, dict):
            out: dict[Any, Any] = {}
            for key, value in obj.items():
                if isinstance(key, str) and key.lower() in SENSITIVE_KEYS and isinstance(value, str):
                    keep = not value or value == PLACEHOLDER or TOKEN_RE.fullmatch(value)
                    out[key] = value if keep else redaction_token(value)
                else:
                    out[key] = self.redact_obj(value)
            return out
        if isinstance(obj, list):
            return [self.redact_obj(v) for v in obj]
        if isinstance(obj, tuple):
            return tuple(self.redact_obj(v) for v in obj)
        return obj
