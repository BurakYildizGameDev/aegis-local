"""Emülatöre konan örnek dosyalar — ADR 0071.

"Şarkı ekle", "Resim seç" gibi düğmeler dosya seçiciyi açar; boş cihazda seçilecek dosya olmadığı için o
düğmelerin arkası görülmüyordu. Dosyalar burada üretilir (pakette ikili dosya yok), koşu bitince silinir.
"""

from __future__ import annotations

import io
import math
import struct
import tempfile
import wave
import zlib
from pathlib import Path

from aegis.core.errors import DriverError
from aegis.drivers.android.adb import AdbClient
from aegis.drivers.android.device_state import DeviceStateGuard

FOLDER = "/storage/emulated/0/Download"
_RATE = 8000


def _wav() -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(_RATE)
        f.writeframes(
            b"".join(
                struct.pack("<h", int(8000 * math.sin(2 * math.pi * 440 * n / _RATE)))
                for n in range(2 * _RATE)
            )
        )
    return out.getvalue()


def _png(size: int = 64) -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    rows = b"".join(b"\0" + bytes(v for x in range(size) for v in (x * 4, y * 4, 128)) for y in range(size))
    header = struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(rows))
        + chunk(b"IEND", b"")
    )


def _pdf() -> bytes:
    text = b"BT /F1 24 Tf 20 100 Td (Aegis) Tj ET"
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Contents 4 0 R"
        b" /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n%s\nendstream" % (len(text), text),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = b"%PDF-1.4\n"
    offsets = []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    table = b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    size = len(objects) + 1
    xref = b"xref\n0 %d\n0000000000 65535 f \n%s" % (size, table)
    trailer = b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (size, len(out))
    return out + xref + trailer


def contents() -> dict[str, bytes]:
    return {
        "aegis-ornek.wav": _wav(),
        "aegis-ornek.png": _png(),
        "aegis-ornek.pdf": _pdf(),
        "aegis-ornek.txt": "Aegis örnek metin\nikinci satır\n".encode(),
    }


def push(adb: AdbClient, guard: DeviceStateGuard) -> str | None:
    """Dosyaları koyar ve medya dizinine ekletir. Konamaması koşuyu durdurmaz: hata metni döner."""
    try:
        with tempfile.TemporaryDirectory(prefix="aegis-ornek-") as folder:
            for name, data in contents().items():
                local = Path(folder) / name
                local.write_bytes(data)
                remote = f"{FOLDER}/{name}"
                guard.record_file(remote)
                adb.run("push", str(local), remote)
                adb.shell(
                    "content", "call", "--uri", "content://media", "--method", "scan_file", "--arg", remote,
                    check=False,
                )  # fmt: skip
    except (DriverError, OSError) as exc:
        return str(exc)
    return None
