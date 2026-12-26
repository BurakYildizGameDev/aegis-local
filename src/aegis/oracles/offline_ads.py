"""İnternet izni olmayan uygulamada reklam teklifi — ADR 0063 (UX-ADS-001).

Uygulamanın sistemden ağ izni yoksa (`network_access: False`) reklam gösteremez. Yine de "ödüllü video izle"
gibi bir satır sunuyorsa bu satır işe yaramaz: çoğunlukla reklamlı sürümden reklamsız sürüme kalmıştır.

Yalnızca açık teklif aranır ("Rewarded Video", "Watch an ad", "Reklam izle") ve reklam gösterdiğini
söyleyen cümle ("Google AdMob may process your advertising ID") aranır. "Reklamsız" ya da "no ads" diyen
uygulama doğruyu söylüyordur. Teklif ve beyan koşu başına birer kez bildirilir.
"""

from __future__ import annotations

from typing import ClassVar

from aegis.core.adtext import is_ad_offer
from aegis.core.events import RunEvent
from aegis.core.findings import Confidence, FindingCandidate, FindingCategory
from aegis.oracles.base import Oracle, OracleContext

RULE = "UX-ADS-001"
EVIDENCE = ("screenshot_now", "ui_tree_now")


class OfflineAdsOracle(Oracle):
    rule_ids: ClassVar[tuple[str, ...]] = (RULE,)

    def __init__(self) -> None:
        self._offline = False
        self._reported: set[str] = set()

    def on_event(self, ctx: OracleContext, event: RunEvent) -> list[FindingCandidate]:
        if event.kind == "phase_changed" and event.data.get("app"):
            self._offline = event.data["app"].get("network_access") is False
            return []
        if not self._offline:
            return []
        if event.kind != "screen_observed" or not event.data.get("is_target_app"):
            return []
        offer = next((str(t) for t in event.data.get("texts") or [] if is_ad_offer(str(t))), None)
        claim = event.data.get("ad_claim")
        if offer is not None and "offer" not in self._reported:
            self._reported.add("offer")
        elif claim and "claim" not in self._reported:
            self._reported.add("claim")
            offer = None
        else:
            return []
        window = str(event.data.get("window_name") or "")
        text = offer or str(claim)
        title, advice = (
            (
                "reklam sunuyor",
                "reklam gösteremez. Satır reklamlı sürümden kalmış olabilir; bu sürümde gizleyin.",
            )
            if offer
            else (
                "reklam gösterdiğini söylüyor",
                "metin bu sürüm için doğru değil. Gizlilik metnini reklamsız sürüme göre düzeltin.",
            )
        )
        return [
            FindingCandidate(
                rule_id=RULE,
                title=f"İnternet izni olmayan uygulama {title} ({window or 'ekran'}): {text[:80]}",
                category=FindingCategory.STABILITY,
                confidence=Confidence.LIKELY,
                fingerprint_key="offline_ads" if offer else "offline_ads|claim",
                description=f"Ekranda {text!r} yazıyor, ama uygulamanın internet izni yok: {advice}",
                related_seqs=(event.seq,),
                evidence_requests=EVIDENCE,
                extra={"text": text, "window_name": window},
            )
        ]
