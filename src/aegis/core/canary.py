"""Canary sözleşme modelleri — TDD-1 §8.4.

Canary üretimi ve kayıt defteri motordadır (A7, `engine/canary.py`). Oracle'lar ona yalnızca
`oracles.base.CanaryLookup` protokolüyle erişir; protokolün döndürdüğü tipler burada tanımlıdır.
"""

from __future__ import annotations

from typing import Literal

from aegis.core.models import ContractModel

CanaryKind = Literal["password", "email", "phone", "number", "free_text", "search", "url", "other"]


class CanaryInfo(ContractModel):
    canary: str  # "AGC-7f3a91-0042-x9"
    kind: CanaryKind
    action_id: str | None = None  # hangi INPUT_TEXT aksiyonuyla girildi
    element_id: str | None = None
    screen_hash: str | None = None


class CanaryHit(ContractModel):
    canary: str
    start: int  # metin içindeki konum
    end: int
