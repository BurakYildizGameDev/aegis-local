"""Bileşen başlatma girdileri — TDD-2 §9, ADR 0026.

`IntentExtra` motorun (bileşen fuzz planı) ürettiği, sürücünün komut satırına çevirdiği tip güvenli
extra'dır. Değer, cihazdaki ayrıştırıcının kabul edeceği aralıkta olmak zorundadır: aralık dışı bir tam
sayı uygulamaya hiç ulaşmadan komutu düşürür (API 34'te ölçüldü) ve deneme sessizce boşa giderdi.

Uzun değerler `repeat` ile tanımlanır (`value` × `repeat`): olay günlüğü kısa kalır ve replay aynı
değeri kayıttan birebir kurar.
"""

from __future__ import annotations

import math
from typing import Literal, Self

from pydantic import Field, model_validator

from aegis.core.models import ContractModel

ExtraType = Literal["string", "int", "long", "float", "bool", "uri", "string_array", "null"]
ExtraValue = bool | int | float | str | tuple[str, ...] | None

# Tek değerin üst sınırı: Windows'ta komut satırı 32.767 karakterle sınırlı.
MAX_EXTRA_CHARS = 20_000
PAD_CHAR = "A"
SPECIAL_FLOATS = frozenset({"NaN", "Infinity", "-Infinity"})
_INT_BITS = {"int": 31, "long": 63}


class IntentExtra(ContractModel):
    key: str = Field(min_length=1)
    type: ExtraType
    value: ExtraValue = None
    repeat: int = Field(default=1, ge=1)  # yalnızca string/uri

    @model_validator(mode="after")
    def _typed(self) -> Self:
        _check_text(self.key, "extra anahtarı")
        value = self.value
        match self.type:
            case "string" | "uri":
                if not isinstance(value, str):
                    raise ValueError(f"{self.key}: {self.type} metin ister")
                _check_text(value, self.key)
                if len(value) * self.repeat > MAX_EXTRA_CHARS:
                    raise ValueError(f"{self.key}: değer {MAX_EXTRA_CHARS} karakter sınırını aşıyor")
            case "int" | "long":
                if not isinstance(value, int) or isinstance(value, bool):
                    raise ValueError(f"{self.key}: {self.type} tam sayı ister")
                limit = 2 ** _INT_BITS[self.type]
                if not -limit <= value < limit:
                    raise ValueError(f"{self.key}: {value} {self.type} aralığında değil")
            case "float":
                if isinstance(value, str):
                    if value not in SPECIAL_FLOATS:
                        raise ValueError(f"{self.key}: float sayı ya da {sorted(SPECIAL_FLOATS)} ister")
                elif (
                    isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value)
                ):
                    raise ValueError(
                        f"{self.key}: float sonlu bir sayı ister (özel değerler metinle verilir)"
                    )
            case "bool":
                if not isinstance(value, bool):
                    raise ValueError(f"{self.key}: bool true/false ister")
            case "string_array":
                if not isinstance(value, tuple) or not value:
                    raise ValueError(f"{self.key}: string_array en az bir öğe ister")
                for item in value:
                    _check_text(item, self.key)
            case "null":
                if value is not None:
                    raise ValueError(f"{self.key}: null değer almaz")
        if self.repeat != 1 and self.type not in {"string", "uri"}:
            raise ValueError(f"{self.key}: repeat yalnızca string/uri için")
        return self

    @property
    def text(self) -> str:
        """string/uri değerinin tamamı (`value` × `repeat`)."""
        return str(self.value) * self.repeat

    def preview(self, limit: int = 40) -> str:
        """Rapor/konsol için kısa gösterim: `user_id="AAAA…" (10000 karakter)`."""
        if self.type == "null":
            return f"{self.key}=null"
        if self.type in {"string", "uri"}:
            size = len(str(self.value)) * self.repeat
            if size > limit:
                return f'{self.key}="{self.text[:limit]}…" ({size} karakter)'
            return f'{self.key}="{self.text}"'
        if isinstance(self.value, tuple):
            return f"{self.key}=[{', '.join(self.value)}]"
        shown = str(self.value).lower() if isinstance(self.value, bool) else str(self.value)
        return f"{self.key}={shown} ({self.type})"


def padded_uri(uri: str, pad: int = 0) -> str:
    """Deep link adresi + `pad` adet dolgu karakteri. Uzun adres günlükte kısa kalır (`repeat` gibi)."""
    _check_text(uri, "deep link")
    if pad < 0 or len(uri) + pad > MAX_EXTRA_CHARS:
        raise ValueError(f"deep link: uzunluk {MAX_EXTRA_CHARS} karakter sınırını aşıyor")
    return uri + PAD_CHAR * pad


def _check_text(text: str, where: str) -> None:
    """Süreç argümanı olarak taşınamayan metinler (NUL, eşsiz surrogate) reddedilir."""
    if "\x00" in text:
        raise ValueError(f"{where}: NUL karakteri komut satırında taşınamaz")
    try:
        text.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise ValueError(f"{where}: geçersiz Unicode") from exc
