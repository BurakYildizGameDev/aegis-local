"""Ekran görüntüsü üzerinde kutu çerçeveleme sınamaları (ADR 0094)."""

from __future__ import annotations

import io

from PIL import Image

from aegis.core.models import Bounds
from aegis.evidence.boxes import COLOR, mark_boxes

WHITE = (255, 255, 255)


def _white_png(size: tuple[int, int] = (100, 100)) -> bytes:
    """Bellekte beyaz bir PNG görüntüsü üretir."""
    buf = io.BytesIO()
    Image.new("RGB", size, WHITE).save(buf, format="PNG")
    return buf.getvalue()


def _open_rgb(data: bytes) -> Image.Image:
    """PNG baytlarını RGB görüntü olarak açar."""
    with Image.open(io.BytesIO(data)) as image:
        return image.convert("RGB")


def test_mark_boxes_draws_frame_leaving_center_and_outside_white() -> None:
    """Çerçeve kenarda COLOR olur; kutunun ortası ve dışı beyaz, boyut aynı kalır."""
    png = _white_png((100, 100))
    box = Bounds(x1=10, y1=20, x2=50, y2=60)

    marked = mark_boxes(png, [box])
    image = _open_rgb(marked)

    assert image.size == (100, 100)
    # Dört kenar COLOR ile çizilir (x2 - 1 ve y2 - 1 kapsayıcı uçtur).
    assert image.getpixel((30, 20)) == COLOR
    assert image.getpixel((30, 59)) == COLOR
    assert image.getpixel((10, 40)) == COLOR
    assert image.getpixel((49, 40)) == COLOR
    # Kutunun ortası ve dışı beyaz kalır.
    assert image.getpixel((30, 40)) == WHITE
    assert image.getpixel((0, 0)) == WHITE
    assert image.getpixel((9, 40)) == WHITE
    assert image.getpixel((50, 40)) == WHITE
    assert image.getpixel((30, 19)) == WHITE
    assert image.getpixel((30, 60)) == WHITE


def test_mark_boxes_draws_two_boxes_and_keeps_dimensions() -> None:
    """İki kutu verildiğinde ikisi de çizilir ve görüntü boyutu değişmez."""
    png = _white_png((100, 100))
    first = Bounds(x1=5, y1=5, x2=35, y2=35)
    second = Bounds(x1=60, y1=60, x2=95, y2=95)

    marked = mark_boxes(png, [first, second])
    image = _open_rgb(marked)

    assert image.size == (100, 100)
    assert image.getpixel((20, 5)) == COLOR
    assert image.getpixel((5, 20)) == COLOR
    assert image.getpixel((20, 20)) == WHITE
    assert image.getpixel((77, 60)) == COLOR
    assert image.getpixel((94, 77)) == COLOR
    assert image.getpixel((77, 77)) == WHITE
    assert image.getpixel((50, 50)) == WHITE


def test_mark_boxes_returns_same_bytes_for_non_png_input() -> None:
    """PNG olmayan bayt dizisi değiştirilmeden geri döner."""
    raw = b"bu gecerli bir png degil"
    box = Bounds(x1=10, y1=10, x2=40, y2=40)
    assert mark_boxes(raw, [box]) == raw
