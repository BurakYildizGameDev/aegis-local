"""İkililerden ASCII ve UTF-16LE dizge ve URL çıkarma — ADR 0045 §5.

Tek geçişli bayt düzenli ifadesiyle çalışır (Python bayt döngüsü kullanmaz); en çok `max_bytes` okur,
ilk görünme sırasını korur, yinelemeleri eler ve `max_strings` sınırında durur.
"""

from __future__ import annotations

import functools
import re
from collections.abc import Iterable

from aegis.static.windows.model import MAX_STRING_SCAN_BYTES, MAX_STRINGS, MIN_STRING_LEN

# URL şeması sonrası boşluk, tırnak ve açısal parantezlerde durur; şema sonrası en az bir karakter ister.
_URL_RE = re.compile(r"https?://[^\s\"'<>/][^\s\"'<>]*")


@functools.lru_cache(maxsize=16)
def _string_pattern(min_len: int) -> re.Pattern[bytes]:
    """ASCII (0x20-0x7E, TAB) ve UTF-16LE (0x20-0x7E, 0xA0-0x17F) dizileri için tek geçişli desen."""
    n = str(min_len).encode("ascii")
    # UTF-16LE önce denenir: kısa `min_len` değerlerinde `A\x00B\x00` iki baytlık birim olarak yakalanır;
    # ASCII bitimindeki `\x00` ise sonraki UTF-16LE dizgesine karışmaz.
    return re.compile(
        rb"(?P<u16>(?:[\x20-\x7e\xa0-\xff]\x00|[\x00-\x7f]\x01){" + n + rb",})|[\x09\x20-\x7e]{" + n + rb",}"
    )


def extract_strings(
    data: bytes,
    *,
    min_len: int = MIN_STRING_LEN,
    max_bytes: int = MAX_STRING_SCAN_BYTES,
    max_strings: int = MAX_STRINGS,
) -> list[str]:
    """Bayt tamponunun ilk `max_bytes` kısmından ASCII ve UTF-16LE dizgeleri çıkarır."""
    if not data or min_len <= 0 or max_bytes <= 0 or max_strings <= 0:
        return []
    buf = data[:max_bytes]
    pattern = _string_pattern(min_len)
    seen: set[str] = set()
    out: list[str] = []
    for match in pattern.finditer(buf):
        raw = match.group()
        text = raw.decode("utf-16le") if match.lastindex is not None else raw.decode("ascii")
        if text not in seen:
            seen.add(text)
            out.append(text)
            if len(out) >= max_strings:
                break
    return out


def find_urls(strings: Iterable[str]) -> list[str]:
    """Dizge koleksiyonundan `http://` ve `https://` URL'lerini sırayla ve tekrarsız çıkarır."""
    seen: set[str] = set()
    out: list[str] = []
    for text in strings:
        if "://" not in text:
            continue
        for match in _URL_RE.finditer(text):
            url = match.group()
            if url not in seen:
                seen.add(url)
                out.append(url)
    return out
