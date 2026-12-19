"""Canary ve depolama taraması sözleşme modelleri — TDD-1 §8.4, TDD-2 §6.11, ADR 0010.

Canary üretimi ve kayıt defteri motordadır (`engine/canary.py`). Oracle'lar ona yalnızca
`oracles.base.CanaryLookup` protokolüyle erişir; protokolün döndürdüğü tipler burada tanımlıdır.
Depolama taraması sürücüde yapılır (`BaseDriver.scan_storage`); sonucu `StorageScan`'dir.
"""

from __future__ import annotations

import re
from typing import Literal

from aegis.core.models import ContractModel

CanaryKind = Literal["password", "email", "phone", "number", "free_text", "search", "url", "other"]
# fuzzer: fuzz payload'u; explorer: keşif sırasında satır içi fuzz; valid_value: formu geçirmek için
# diğer alanlara yazılan geçerli değer; setup_flow: setup flow'daki `secret: true` değer (ADR 0010).
CanaryOrigin = Literal["fuzzer", "explorer", "valid_value", "setup_flow", "stress"]
StoreKind = Literal["prefs", "db", "files", "registry", "other"]

# Biçim: `AGC-<ad alanı 6 hex>-<sıra ≥4 hane>-<crc 2>`; parola sürümü `Agc!…` (büyük/küçük harf,
# rakam ve sembol içerir: parola kurallarını geçer).
CANARY_RE = re.compile(r"A(?:GC-|gc!)[0-9a-f]{6}-\d{4,}-[0-9a-z]{2}")


class CanaryInfo(ContractModel):
    # "AGC-7f3a91-0042-x9". Setup flow sırrında değerin kendisi DEĞİL maske belirteci tutulur
    # (`***REDACTED:…***`): bulgu metinlerine sır sızmaz.
    canary: str
    kind: CanaryKind
    origin: CanaryOrigin = "fuzzer"
    action_id: str | None = None  # hangi INPUT_TEXT aksiyonuyla girildi
    element_id: str | None = None
    screen_hash: str | None = None
    payload_id: str | None = None


class CanaryHit(ContractModel):
    canary: str
    start: int  # metin içindeki konum
    end: int


class StorageHit(ContractModel):
    value: str  # eşleşen izlenen değer (motor sır ise maskeler)
    path: str  # uygulama veri dizinine göre, ör. shared_prefs/login.xml
    store: StoreKind
    location: str = ""  # prefs: anahtar; db: tablo.sütun
    excerpt: str = ""  # değerin «…» ile değiştirildiği kısa alıntı


class StorageScan(ContractModel):
    supported: bool  # False → bu sürücü/uygulama için tarama yapılamıyor (ör. debuggable değil)
    files_scanned: int = 0
    bytes_scanned: int = 0
    skipped: tuple[str, ...] = ()  # "databases/big.db: 60 MB > sınır" gibi
    hits: tuple[StorageHit, ...] = ()
    error: str | None = None
