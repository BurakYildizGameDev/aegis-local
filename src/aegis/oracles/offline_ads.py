"""İnternet izni olmayan uygulamada reklam teklifi — ADR 0063 (UX-ADS-001).

Uygulamanın sistemden ağ izni yoksa (`network_access: False`) reklam gösteremez. Yine de "ödüllü video izle"
gibi bir satır sunuyorsa bu satır işe yaramaz: çoğunlukla reklamlı sürümden reklamsız sürüme kalmıştır.

Yalnızca açık teklif aranır ("Rewarded Video", "Watch an ad", "Reklam izle"). "Reklamsız" ya da "no ads" diyen
uygulama doğruyu söylüyordur. Pencere başına değil, koşu başına bir bulgu verilir.
"""

from __future__ import annotations

import re
from typing import ClassVar

from aegis.core.events import RunEvent
from aegis.core.findings import Confidence, FindingCandidate, FindingCategory
from aegis.oracles.base import Oracle, OracleContext

RULE = "UX-ADS-001"
EVIDENCE = ("screenshot_now", "ui_tree_now")
MAX_TEXT = 80  # düğme ve menü satırı kısadır; uzun metin açıklama ya da kullanıcı içeriğidir

AD_OFFER = re.compile(
    r"\brewarded (video|ad)s?\b|"
    r"\bwatch (an? |the |this )?(short |video |rewarded )*(ads?|advert(isement)?s?)\b|"
    r"\bödüllü (video|reklam)|"
    r"\breklam(ı|ları)? (izle|seyret)",
    re.IGNORECASE,
)
_NEGATED = re.compile(
    r"\b(no|without|never|don['’]t|skip|block)\b|\b(yok|olmadan|engelle)|izleme(den|yin)", re.I
)


def is_ad_offer(text: str) -> bool:
    return len(text) <= MAX_TEXT and bool(AD_OFFER.search(text)) and not _NEGATED.search(text)


class OfflineAdsOracle(Oracle):
    rule_ids: ClassVar[tuple[str, ...]] = (RULE,)

    def __init__(self) -> None:
        self._offline = False
        self._reported = False

    def on_event(self, ctx: OracleContext, event: RunEvent) -> list[FindingCandidate]:
        if event.kind == "phase_changed" and event.data.get("app"):
            self._offline = event.data["app"].get("network_access") is False
            return []
        if self._reported or not self._offline:
            return []
        if event.kind != "screen_observed" or not event.data.get("is_target_app"):
            return []
        text = next((str(t) for t in event.data.get("texts") or [] if is_ad_offer(str(t))), None)
        if text is None:
            return []
        self._reported = True
        window = str(event.data.get("window_name") or "")
        return [
            FindingCandidate(
                rule_id=RULE,
                title=f"İnternet izni olmayan uygulama reklam sunuyor ({window or 'ekran'}): {text}",
                category=FindingCategory.STABILITY,
                confidence=Confidence.LIKELY,
                fingerprint_key="offline_ads",
                description=(
                    f"Ekranda {text!r} yazıyor, ama uygulamanın internet izni yok: reklam gösteremez. Satır "
                    "reklamlı sürümden kalmış olabilir; bu sürümde gizleyin."
                ),
                related_seqs=(event.seq,),
                evidence_requests=EVIDENCE,
                extra={"text": text, "window_name": window},
            )
        ]
