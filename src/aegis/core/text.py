"""Dış kaynaktan gelen metnin JSON'a yazılabilir hâle getirilmesi."""

from __future__ import annotations

from typing import Any


def clean_text(text: str) -> str:
    """Eşi olmayan UTF-16 vekil karakterini (yarım emoji) U+FFFD yapar; geçerli metin değişmez.

    Windows metinleri UTF-16 birimleriyle tutar; uygulama bir emojiyi ortadan bölerse okunan dize UTF-8'e
    yazılamaz ve olay günlüğü koşuyu düşürür (W9b, JabRef)."""
    if text.isascii():
        return text
    return text.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace")


def clean_data(value: Any) -> Any:
    """`clean_text`'i iç içe sözlük ve listelere uygular."""
    if isinstance(value, str):
        return clean_text(value)
    if isinstance(value, dict):
        return {clean_data(key): clean_data(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [clean_data(item) for item in value]
    return value
