"""Ekran görüntülerini PNG'ye dönüştüren yardımcılar."""

from __future__ import annotations

import struct
import zlib
from pathlib import Path

from aegis.core.errors import DriverError


def _chunk(kind: bytes, data: bytes) -> bytes:
    body = kind + data
    return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)


def encode_png(width: int, height: int, bgra: bytes) -> bytes:
    """BGRA piksel dizisini filtre 0 kullanan RGB PNG'ye kodlar."""
    if width <= 0 or height <= 0 or len(bgra) != width * height * 4:
        raise ValueError("Geçersiz görüntü boyutu veya BGRA uzunluğu")
    rows = bytearray()
    stride = width * 4
    for y in range(height):
        rows.append(0)
        for x in range(width):
            b, g, r = bgra[y * stride + x * 4 : y * stride + x * 4 + 3]
            rows.extend((r, g, b))
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", ihdr)
        + _chunk(b"IDAT", zlib.compress(bytes(rows)))
        + _chunk(b"IEND", b"")
    )


def is_black(bgra: bytes, threshold: int = 8) -> bool:
    """Tüm piksellerin RGB bileşenleri eşikten düşükse True döndürür."""
    if len(bgra) % 4:
        raise ValueError("BGRA verisi dört baytlık piksel olmalı")
    return all(max(bgra[i], bgra[i + 1], bgra[i + 2]) < threshold for i in range(0, len(bgra), 4))


def capture_window(hwnd: int, dest: Path) -> tuple[Path, bool]:
    """Pencerenin sanal ekranla kesişimini yakalar ve PNG olarak yazar."""
    from aegis.drivers.windows.win32 import capture_rect, virtual_screen, window_rect

    left, top, right, bottom = window_rect(hwnd)
    vx, vy, vw, vh = virtual_screen()
    x1, y1 = max(left, vx), max(top, vy)
    x2, y2 = min(right, vx + vw), min(bottom, vy + vh)
    if x2 <= x1 or y2 <= y1:
        raise DriverError("Pencere ekran dışında veya boş")
    width, height, bgra = capture_rect(x1, y1, x2, y2)
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(encode_png(width, height, bgra))
    return dest, is_black(bgra)
