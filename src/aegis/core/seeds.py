"""Tohum türetme ve koşu bağlamı — TDD-2 §5 "Tohum (Seed) ve Saat", altın kural K3.

Tüm rastgelelik tek bir ana tohumdan (`master_seed`) türetilen alt üreteçlerden gelir. Her bileşen
kendi etiketli üretecini alır; böylece bir bileşene yeni rastgele çağrı eklemek diğerlerinin
dizisini KAYDIRMAZ.
"""

from __future__ import annotations

import hashlib
import random
import secrets

from aegis.core.clock import Clock


def derive_seed(master_seed: int, *labels: str) -> int:
    """`master_seed` ve etiketlerden 64 bitlik kararlı alt tohum üretir."""
    digest = hashlib.sha256(f"{master_seed}|{'|'.join(labels)}".encode()).digest()
    return int.from_bytes(digest[:8], "big")


def new_master_seed() -> int:
    """Kullanıcı tohum vermediğinde: 32 bitlik rastgele tohum (run_started olayına yazılır)."""
    return secrets.randbits(32)


class RunContext:
    """Bir koşunun determinizm bağlamı: ana tohum + saat."""

    def __init__(self, master_seed: int, clock: Clock) -> None:
        self.master_seed = master_seed
        self.clock = clock

    def rng(self, *labels: str) -> random.Random:
        """Etiketli alt üreteç, ör. `ctx.rng("fuzzer")`, `ctx.rng("explorer", screen_hash)`.

        Aynı etiketlerle her çağrı AYNI başlangıç durumunda yeni bir üreteç döndürür.
        """
        return random.Random(derive_seed(self.master_seed, *labels))
