"""Ekran görüntüsünde öğeleri çerçeveleme — ADR 0094."""

from __future__ import annotations

import io
from collections.abc import Sequence

from aegis.core.models import Bounds

COLOR = (229, 57, 53)
WIDTH = 6


def mark_boxes(png: bytes, boxes: Sequence[Bounds]) -> bytes:
    """`png` üstünde `boxes`'ı kırmızı çerçeveler. Görüntü okunamıyor ya da Pillow yoksa özgün veri döner:
    çerçevesiz kanıt, hiç kanıt olmamasından iyidir."""
    try:
        from PIL import Image, ImageDraw
    except ImportError:  # pragma: no cover - Pillow cihaz sürücüsüyle gelir
        return png
    try:
        image = Image.open(io.BytesIO(png)).convert("RGB")
    except OSError:
        return png
    draw = ImageDraw.Draw(image)
    for box in boxes:
        draw.rectangle((box.x1, box.y1, box.x2 - 1, box.y2 - 1), outline=COLOR, width=WIDTH)
    out = io.BytesIO()
    image.save(out, format="PNG")
    return out.getvalue()
