"""Hata diyaloğu oracle'ı — TDD-1 §10 (UX-ERRDLG-001), TDD-2 §10 (Snackbar/Toast).

Hedef uygulamanın ekranında (diyalog, Snackbar, düz metin) kullanıcıya ham ya da genel bir hata metni
gösteriliyorsa bulgu: "beklenmeyen hata", "something went wrong", tek başına "null"/"undefined"/"NaN",
ekrana sızmış istisna adı. Metinler `screen_observed.texts` alanından okunur (motor yalnızca hedef
uygulamanın düzenlenemez metinlerini yazar; kullanıcı girdisi ve parola alanı yoktur).

Parmak izi: pencere adı + eşleşen desenin kimliği: aynı ekrandaki aynı tür hata bir bulgudur.
"""

from __future__ import annotations

import re
from typing import ClassVar

from aegis.core.events import RunEvent
from aegis.core.findings import Confidence, FindingCandidate, FindingCategory
from aegis.oracles.base import Oracle, OracleContext

RULE = "UX-ERRDLG-001"
EVIDENCE = ("screenshot_now", "ui_tree_now", "log_window:-5s:+1s")

# (kimlik, desen) — TR + EN. Tam eşleşme gerektirenler ^…$ ile.
PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "generic_en",
        re.compile(
            r"(?i)\b(something went wrong|unexpected error|an error (has )?occurred|"
            r"unknown error|unfortunately,? .* has stopped|oops)\b"
        ),
    ),
    (
        "generic_tr",
        re.compile(
            r"(?i)(beklenmeyen (bir )?hata|bir hata oluştu|bir şeyler ters gitti|"
            r"hata oluştu|bilinmeyen (bir )?hata)"
        ),
    ),
    ("raw_null", re.compile(r"^\s*(null|undefined|NaN|\[object Object\])\s*$")),
    (
        "raw_exception",
        re.compile(
            r"\b(java|kotlin|android)\.[\w.]*(Exception|Error)\b|"
            r"\b\w+(Exception|Error): "
        ),
    ),
)


def match_error(text: str) -> str | None:
    for ident, pattern in PATTERNS:
        if pattern.search(text):
            return ident
    return None


class ErrorDialogOracle(Oracle):
    rule_ids: ClassVar[tuple[str, ...]] = (RULE,)

    def on_event(self, ctx: OracleContext, event: RunEvent) -> list[FindingCandidate]:
        if event.kind != "screen_observed" or not event.data.get("is_target_app"):
            return []
        window = str(event.data.get("window_name") or "")
        out: list[FindingCandidate] = []
        seen: set[str] = set()
        for text in event.data.get("texts") or []:
            ident = match_error(str(text))
            if ident is None or ident in seen:
                continue
            seen.add(ident)
            out.append(
                FindingCandidate(
                    rule_id=RULE,
                    title=f"Kullanıcıya hata metni gösterildi ({window or 'ekran'}): {str(text)[:80]}",
                    category=FindingCategory.STABILITY,
                    confidence=Confidence.LIKELY,
                    fingerprint_key=f"errdlg|{window}|{ident}",
                    description=(
                        f"Ekranda genel/ham bir hata metni görüldü: {str(text)[:300]!r}. Hata yakalanmış ama "
                        "kullanıcıya anlamlı bir mesaj ya da kurtarma yolu sunulmamış olabilir."
                    ),
                    related_seqs=(event.seq,),
                    evidence_requests=EVIDENCE,
                    extra={"pattern": ident, "text": str(text)[:300], "window_name": window},
                )
            )
        return out
