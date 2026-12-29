"""Alan tipi çıkarımı — TDD-1 §8.1.

Her düzenlenebilir alan için olası anlam çıkarılır; payload seçimi ve "geçerli değer" doldurma buna
göre yapılır. Sinyaller öncelik sırasıyla:

1. `password=True` → `password`
2. Sürücünün verdiği giriş tipi (`attributes["input_type"]`; ör. `textEmailAddress`, `number`,
   `phone`). Bazı UI ağacı araçları bunu vermez → sonraki sinyaller yedektir.
3. Alanın kendi ipucu / kimliği / içerik açıklaması (TR+EN anahtar kelimeler)
4. Çevredeki etiket: alanın hemen üstündeki ya da solundaki düzenlenemez metin
5. Hiçbiri → `free_text`

Eşleştirme kelime düzeyindedir (`tel` "hotel"i yakalamaz): kimlikler camelCase/snake_case'ten
bölünür, Türkçe harfler sadeleştirilir (ş→s, ı/İ→i …) ki "ŞİFRE", "şifre" ve "sifre" aynı olsun.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from aegis.core.models import ScreenState, UIElement

FieldType = str  # payloads.FIELD_TYPES içinden biri

_FOLD = str.maketrans({"ş": "s", "ğ": "g", "ü": "u", "ö": "o", "ç": "c", "ı": "i", "â": "a", "î": "i"})
_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
_WORD = re.compile(r"[a-z0-9]+")

# Öncelik sırası önemlidir: parola, e-posta ve sohbet daha özgüldür.
KEYWORDS: tuple[tuple[FieldType, frozenset[str], tuple[str, ...]], ...] = (
    # (tip, tek kelimeler, çok kelimeli ifadeler)
    ("password", frozenset({"password", "passwd", "pwd", "pass", "parola", "sifre", "pin", "passcode"}), ()),
    ("email", frozenset({"email", "mail", "eposta"}), ("e mail", "e posta")),
    ("chat", frozenset({"chat", "sohbet", "assistant", "asistan", "ask", "sor", "prompt"}), ("message the",)),
    ("phone", frozenset({"phone", "tel", "telefon", "gsm", "mobile", "cep", "msisdn"}), ("cep no",)),
    ("url", frozenset({"url", "uri", "link", "website", "http", "https", "baglanti"}), ("web site",)),
    ("search", frozenset({"search", "ara", "arama", "find", "query", "sorgu", "filter", "filtre"}), ()),
    (
        "number",
        frozenset(
            {
                "amount", "tutar", "miktar", "number", "num", "qty", "quantity", "adet", "age", "yas",
                "price", "fiyat", "count", "sayi", "year", "yil", "zip", "otp", "code", "kod",
            }
        ),
        ("posta kodu",),
    ),
)  # fmt: skip

# "Parola tekrarı" alanı: aynı tipteki önceki alanın değerini ister
CONFIRMED_TYPES = frozenset({"password", "email"})
_CONFIRM_WORDS = frozenset(
    {
        "confirm", "confirmation", "confirmed", "repeat", "repeated", "retype", "reenter", "again", "verify",
        "verification", "tekrar", "tekrari", "tekrarla", "tekrarlayin", "yeniden", "dogrula", "dogrulama",
        "dogrulayin", "password2", "passwd2", "pwd2", "pass2", "parola2", "sifre2", "email2", "mail2",
    }
)  # fmt: skip
_CONFIRM_PHRASES = ("re enter", "re type")

# Android inputType sınıf/varyasyon adları → tip (sürücü bu adları virgül/| ile ayrılmış verir)
INPUT_TYPES: dict[str, FieldType] = {
    "textpassword": "password",
    "numberpassword": "password",
    "textvisiblepassword": "password",
    "textwebpassword": "password",
    "textemailaddress": "email",
    "textwebemailaddress": "email",
    "number": "number",
    "numberdecimal": "number",
    "numbersigned": "number",
    "phone": "phone",
    "texturi": "url",
}


def fold(text: str) -> str:
    """Küçük harf + Türkçe sadeleştirme (İ/I → i)."""
    return text.replace("İ", "i").replace("I", "i").lower().translate(_FOLD)


def words(text: str) -> list[str]:
    """camelCase / snake_case / kaynak kimliği (`pkg:id/et_email`) → kelimeler."""
    if ":id/" in text:
        text = text.split(":id/", 1)[1]
    return _WORD.findall(fold(_CAMEL.sub(" ", text)))


def classify_text(texts: Iterable[str]) -> FieldType | None:
    tokens: list[str] = []
    for text in texts:
        if text:
            tokens.extend(words(text))
    if not tokens:
        return None
    token_set = set(tokens)
    joined = " ".join(tokens)
    for field_type, single, phrases in KEYWORDS:
        if token_set & single or any(p in joined for p in phrases):
            return field_type
    return None


def _input_type(element: UIElement) -> FieldType | None:
    raw = element.attributes.get("input_type")
    if not isinstance(raw, str) or not raw:
        return None
    for part in re.split(r"[|, ]+", raw):
        mapped = INPUT_TYPES.get(part.strip().lower())
        if mapped:
            return mapped
    return None


def nearby_label(element: UIElement, screen: ScreenState) -> str | None:
    """Alanın hemen üstünde (yatayda örtüşen) ya da aynı hizada solunda duran en yakın düzenlenemez metin."""
    box = element.bounds
    best: tuple[int, str] | None = None
    for other in screen.elements:
        if other is element or other.editable or not other.text.strip():
            continue
        b = other.bounds
        overlaps_x = b.x1 < box.x2 and b.x2 > box.x1
        overlaps_y = b.y1 < box.y2 and b.y2 > box.y1
        if overlaps_x and b.y2 <= box.y1 + 4:
            distance = box.y1 - b.y2
        elif overlaps_y and b.x2 <= box.x1 + 4:
            distance = box.x1 - b.x2
        else:
            continue
        if distance > 200:
            continue
        if best is None or distance < best[0]:
            best = (distance, other.text)
    return best[1] if best else None


def is_confirmation(element: UIElement, screen: ScreenState) -> bool:
    """Alan başka bir alanın tekrarı mı? Kendi ipucu/kimliği, yoksa yanındaki etiket söyler."""
    own = (element.hint, element.locator.resource_id or "", element.content_desc)
    return any(
        _CONFIRM_WORDS & set(tokens) or any(p in " ".join(tokens) for p in _CONFIRM_PHRASES)
        for tokens in map(words, (*own, nearby_label(element, screen) or ""))
    )


def refine(guess: FieldType, input_type: str, ime_action: str) -> FieldType:
    """Klavyeye bildirilen tür, addan yapılan tahminden güvenilirdir (ADR 0086). Düz metin alanı bir şey
    kanıtlamaz: tahmin kalır, yalnız "Ara" tuşu serbest metni arama kutusu yapar."""
    told = INPUT_TYPES.get(input_type.lower())
    if told is not None:
        return guess if guess == "phone" and told == "number" else told
    return "search" if guess == "free_text" and ime_action == "search" else guess


def infer_field_type(element: UIElement, screen: ScreenState | None = None) -> FieldType:
    if element.password:
        return "password"
    by_type = _input_type(element)
    if by_type:
        return by_type
    own = classify_text((element.hint, element.locator.resource_id or "", element.content_desc))
    if own:
        return own
    if screen is not None:
        label = nearby_label(element, screen)
        if label:
            by_label = classify_text((label,))
            if by_label:
                return by_label
    return "free_text"
