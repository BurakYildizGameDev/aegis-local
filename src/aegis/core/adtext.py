"""Ekrandaki reklam metinleri (ADR 0063): açık reklam teklifi ve "uygulama reklam gösterir" beyanı."""

from __future__ import annotations

import re

OFFER_LEN = 80  # düğme ve menü satırı kısadır; uzun metin açıklama ya da kullanıcı içeriğidir

_OFFER = re.compile(
    r"\brewarded (video|ad)s?\b|"
    r"\bwatch (an? |the |this )?(short |video |rewarded )*(ads?|advert(isement)?s?)\b|"
    r"\bödüllü (video|reklam)|"
    r"\breklam(ı|ları)? (izle|seyret)",
    re.IGNORECASE,
)
# AdMob'un adı her dilde aynıdır; öteki kalıplar İngilizce ve Türkçe'dir.
_CLAIM = re.compile(
    r"(?<![a-z])admob(?![a-z])|"  # Korece ek ada bitişir: \b yetmez
    r"\b(this|the|our) app(lication)? (shows|displays|contains|serves|uses) (\w+ )?(ads|advertis\w+)\b|"
    r"\b(uygulama|uygulamamız) (\w+ )?reklam(lar)? (gösterir|içerir)",
    re.IGNORECASE,
)
_NEGATED = re.compile(
    r"\b(no|not|without|never|skip|block\w*|remov\w+)\b|n['’]t\b|\b(yok|olmadan|değil|engelle\w*)|"
    r"izleme(den|yin)|\w+(maz|mez)\b",
    re.IGNORECASE,
)
_SENTENCE = re.compile(r"(?<=[.!?。।])\s*|\n+")


def is_ad_offer(text: str) -> bool:
    return len(text) <= OFFER_LEN and bool(_OFFER.search(text)) and not _NEGATED.search(text)


def ad_claim(text: str) -> str | None:
    """Uygulamanın reklam gösterdiğini söyleyen ilk cümle; olumsuz cümle ("AdMob kullanmaz") sayılmaz."""
    if not _CLAIM.search(text):
        return None
    for sentence in _SENTENCE.split(text):
        # Tek başına "AdMob" (lisans listesi satırı) beyan değildir.
        if _CLAIM.search(sentence) and len(sentence.split()) >= 4 and not _NEGATED.search(sentence):
            return sentence.strip()[:200]
    return None
