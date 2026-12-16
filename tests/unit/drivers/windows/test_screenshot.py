"""PNG kodlayıcısının saf doğruluk testleri."""

import struct
import zlib

from aegis.drivers.windows.screenshot import encode_png, is_black


def test_encode_png_rgb_rows() -> None:
    # İki piksel: kırmızı, yeşil (girdi BGRA).
    png = encode_png(2, 1, bytes((0, 0, 255, 255, 0, 255, 0, 255)))
    assert png.startswith(b"\x89PNG\r\n\x1a\n")
    cursor = 8
    chunks = {}
    while cursor < len(png):
        length = struct.unpack(">I", png[cursor : cursor + 4])[0]
        kind = png[cursor + 4 : cursor + 8]
        chunks[kind] = png[cursor + 8 : cursor + 8 + length]
        cursor += 12 + length
    assert struct.unpack(">IIBBBBB", chunks[b"IHDR"]) == (2, 1, 8, 2, 0, 0, 0)
    assert zlib.decompress(chunks[b"IDAT"]) == bytes((0, 255, 0, 0, 0, 255, 0))


def test_is_black() -> None:
    assert is_black(bytes((0, 2, 7, 255, 7, 7, 7, 255)))
    assert not is_black(bytes((0, 0, 8, 255)))
