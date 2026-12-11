"""Canary üretimi ve kayıt defteri — TDD-1 §8.4, ADR 0010.

Canary, fuzzer'ın ürettiği ve dünyada başka hiçbir yerde olmayan işaretli değerdir:
`AGC-<ad alanı>-<sıra>-<crc>` (ör. `AGC-7f3a91-0042-x9`). Parola alanları için büyük/küçük harf,
rakam ve sembol içeren sürüm üretilir: `Agc!7f3a91-0043-k2`.

**Ad alanı tohumdan türetilir** (ADR 0010): aynı tohum → aynı canary dizisi. Böylece aynı tohumla
`events.jsonl` bayt bayt aynı kalır (A2 sözleşmesi) ve replay aynı değerleri yeniden üretir.
Önceki bir koşudan cihazda kalmış veriyle karışmayı koşu başında temizlenen loglar ve setup'taki
veri sıfırlaması önler; farklı tohumların ad alanları farklıdır.

`CanaryRegistry` `oracles.base.CanaryLookup`'ı yapısal olarak karşılar: her canary'nin hangi alana,
hangi aksiyonla, hangi tipte girildiğini tutar. Setup flow'daki `secret: true` değerler de (en az
`min_secret_length` karakterse) izlenir; kayıtta değerin kendisi yerine maske belirteci saklanır.
"""

from __future__ import annotations

import hashlib
import zlib

from aegis.core.canary import CANARY_RE, CanaryHit, CanaryInfo, CanaryKind, CanaryOrigin
from aegis.core.redaction import TOKEN_RE, redaction_token
from aegis.core.textsearch import AhoCorasick

_BASE36 = "0123456789abcdefghijklmnopqrstuvwxyz"


def canary_namespace(master_seed: int) -> str:
    return hashlib.sha256(f"aegis-canary:{master_seed}".encode()).hexdigest()[:6]


def _crc2(body: str) -> str:
    value = zlib.crc32(body.encode()) % (36 * 36)
    return _BASE36[value // 36] + _BASE36[value % 36]


def is_valid_canary(text: str) -> bool:
    """Biçim ve CRC doğru mu? (Kesilmiş/bozulmuş bir canary eşleşme sayılmaz.)"""
    if not CANARY_RE.fullmatch(text):
        return False
    body, crc = text[4:].rsplit("-", 1)
    return _crc2(body) == crc


class CanaryFactory:
    def __init__(self, namespace: str) -> None:
        self.namespace = namespace
        self._seq = 0

    @property
    def issued(self) -> int:
        return self._seq

    def new(self, kind: CanaryKind = "free_text") -> str:
        self._seq += 1
        body = f"{self.namespace}-{self._seq:04d}"
        prefix = "Agc!" if kind == "password" else "AGC-"
        return f"{prefix}{body}-{_crc2(body)}"


class CanaryRegistry:
    """Üretilen canary'ler + izlenen sırlar. `values()` sürücüye `watch_strings` ile gider."""

    def __init__(self, factory: CanaryFactory, min_secret_length: int = 6) -> None:
        self.factory = factory
        self.min_secret_length = min_secret_length
        self._infos: dict[str, CanaryInfo] = {}  # izlenen değer → bilgi
        self._by_token: dict[str, str] = {}  # maske belirteci → izlenen değer (sırlar)
        self._automaton: AhoCorasick | None = None

    # ---- kayıt
    def issue(
        self,
        kind: CanaryKind,
        origin: CanaryOrigin = "fuzzer",
        *,
        element_id: str | None = None,
        screen_hash: str | None = None,
        payload_id: str | None = None,
    ) -> str:
        value = self.factory.new(kind)
        self._infos[value] = CanaryInfo(
            canary=value,
            kind=kind,
            origin=origin,
            element_id=element_id,
            screen_hash=screen_hash,
            payload_id=payload_id,
        )
        self._automaton = None
        return value

    def adopt(
        self,
        value: str,
        kind: CanaryKind,
        origin: CanaryOrigin = "fuzzer",
        *,
        payload_id: str | None = None,
    ) -> bool:
        """(A10) Kayıtlı bir koşunun canary'sini AYNI değerle izlemeye alır (replay). Fabrika sayacı
        değişmez; değer zaten izleniyorsa False."""
        if value in self._infos or not is_valid_canary(value):
            return False
        self._infos[value] = CanaryInfo(canary=value, kind=kind, origin=origin, payload_id=payload_id)
        self._automaton = None
        return True

    def bind_action(self, value: str, action_id: str) -> None:
        """Canary'yi giren aksiyonun kimliği (aksiyon numarası gönderimden hemen önce bellidir)."""
        info = self._infos.get(value)
        if info is not None and info.action_id is None:
            self._infos[value] = info.model_copy(update={"action_id": action_id})

    def watch_secret(self, secret: str, kind: CanaryKind, element_id: str | None = None) -> bool:
        """Setup flow sırrını izlemeye alır (ADR 0010). Kısa değerler her yerde eşleşir: alınmaz."""
        if len(secret) < self.min_secret_length or secret in self._infos:
            return False
        token = redaction_token(secret)
        self._infos[secret] = CanaryInfo(canary=token, kind=kind, origin="setup_flow", element_id=element_id)
        self._by_token[token] = secret
        self._automaton = None
        return True

    # ---- sorgu (CanaryLookup)
    def values(self) -> tuple[str, ...]:
        return tuple(self._infos)

    def find(self, text: str) -> list[CanaryHit]:
        hits = [CanaryHit(canary=m.value, start=m.start, end=m.end) for m in self._ac().find_all(text)]
        # Olay günlüğüne maskelenmiş olarak yazılmış sırlar da tanınır.
        for match in TOKEN_RE.finditer(text):
            if match.group() in self._by_token:
                hits.append(CanaryHit(canary=match.group(), start=match.start(), end=match.end()))
        return sorted(hits, key=lambda h: (h.start, h.end))

    def info(self, canary: str) -> CanaryInfo | None:
        value = self._by_token.get(canary, canary)
        return self._infos.get(value)

    def _ac(self) -> AhoCorasick:
        if self._automaton is None:
            self._automaton = AhoCorasick(self._infos)
        return self._automaton

    def __len__(self) -> int:
        return len(self._infos)
