"""Algısal ekran hash'i — TDD-1 §7.3 `coordinate_grid`.

Ağaçsız ekranlarda (canvas/oyun) ekran kimliği ekran görüntüsünden çıkarılır: 8×8 gri ölçek ortalama
hash (aHash, 64 bit). Küçük farklar (imleç, sayaç) hash'i çoğunlukla değiştirmez; farklı sahneler
değiştirir. Ek bağımlılık istemez: Pillow varsa kullanılır (cihaz sürücüsü ekstrası onu zaten getirir), yoksa
`None` döner ve sürücünün hash'i korunur.
"""

from __future__ import annotations

import io
from pathlib import Path

HASH_SIZE = 8


def average_hash(image: Path | bytes) -> str | None:
    try:
        from PIL import Image
    except ImportError:  # pragma: no cover - Pillow her geliştirme ortamında var
        return None
    data = image.read_bytes() if isinstance(image, Path) else image
    try:
        with Image.open(io.BytesIO(data)) as img:
            small = img.convert("L").resize((HASH_SIZE, HASH_SIZE))
            pixels = list(small.tobytes())  # "L" kipi: piksel başına bir bayt
    except Exception:
        return None
    mean = sum(pixels) / len(pixels)
    bits = 0
    for value in pixels:
        bits = (bits << 1) | (1 if value > mean else 0)
    return f"{bits:016x}"


def hamming(a: str, b: str) -> int:
    return bin(int(a, 16) ^ int(b, 16)).count("1")
