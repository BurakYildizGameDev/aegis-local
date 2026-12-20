"""Windows girdi yüzeyi için belirlenimci bozuk örnek dosyaları."""

from __future__ import annotations

import random
import re
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class SampleFile:
    id: str
    path: Path
    size: int


SAMPLE_IDS = (
    "empty",
    "one_byte",
    "bom_only",
    "bad_utf8",
    "truncated_json",
    "truncated_xml",
    "deep_nesting",
    "long_line",
    "random_bytes",
    "zip_header",
    "wrong_magic_png",
    "huge",
)


def sample_path(ext: str, out_dir: Path, sample_id: str) -> Path:
    """Örnek dosyasının güvenli ve belirlenimci yolunu döndürür."""
    if not re.fullmatch(r"\.[a-z0-9_-]+", ext):
        raise ValueError("Uzantı noktalı ve küçük harfli olmalıdır")
    folder = re.sub(r"[^a-z0-9_-]", "", ext[1:].lower()) or "file"
    if sample_id not in SAMPLE_IDS:
        raise ValueError("Bilinmeyen örnek kimliği")
    return out_dir / folder / f"{sample_id}{ext}"


def write_samples(ext: str, out_dir: Path, rng: random.Random, max_bytes: int) -> list[SampleFile]:
    """Bozuk örnekleri belirtilen boyut sınırı içinde yazar."""
    if not re.fullmatch(r"\.[a-z0-9_-]+", ext):
        raise ValueError("Uzantı noktalı, küçük harfli ve yol ayırıcı içermeyen biçimde olmalıdır")
    folder = sample_path(ext, out_dir, "empty").parent
    folder.mkdir(parents=True, exist_ok=True)
    n = max(0, max_bytes)
    values = [
        b"",
        b"{",
        b"\xef\xbb\xbf",
        b"\xc3\x28\xa0\xa1\xff\xfe",
        b'{"title": "a", "content": "',
        b'<?xml version="1.0"?><note><title>a</ti',
        b"[" * min(10000, n // 2) + b"]" * min(10000, n // 2),
        b"A" * min(n, 1_000_000),
        rng.randbytes(4096),
        b"PK\x03\x04" + bytes(26),
        b"\x89PNG\r\n\x1a\n" + rng.randbytes(8),
        None,
    ]
    result = []
    for sample_id, data in zip(SAMPLE_IDS, values, strict=True):
        path = sample_path(ext, out_dir, sample_id)
        if data is None:
            with path.open("wb") as stream:
                remaining = n
                block = bytes(min(65536, n))
                while remaining:
                    amount = min(remaining, len(block))
                    stream.write(block[:amount])
                    remaining -= amount
        else:
            path.write_bytes(data[:n])
        result.append(SampleFile(sample_id, path, path.stat().st_size))
    return result
