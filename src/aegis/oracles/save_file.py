"""Kayıt dosyası oracle'ı — Faz 22b, ADR 0060 (STAB-SAVE-001).

Sürücü, arka planda öldürülen sürecin dosyalarını önce, sonra ve yeniden açılınca karşılaştırır; hasar
kalırsa öne getirme sonucunda `damaged_saves` döner. Kaybolan dosyayı uygulama
bilerek silmiş olabilir: "olası".
"""

from __future__ import annotations

from typing import Any, ClassVar

from aegis.core.events import RunEvent
from aegis.core.findings import Confidence, FindingCandidate, FindingCategory
from aegis.oracles.base import Oracle, OracleContext

RULE = "STAB-SAVE-001"
_WHAT = {"missing": "kayboldu", "empty": "boş kaldı", "broken": "bozuldu"}


class SaveFileOracle(Oracle):
    rule_ids: ClassVar[tuple[str, ...]] = (RULE,)

    def __init__(self) -> None:
        self._seen: set[str] = set()

    def on_event(self, ctx: OracleContext, event: RunEvent) -> list[FindingCandidate]:
        if event.kind != "action_performed":
            return []
        achieved: dict[str, Any] = (event.data.get("result") or {}).get("achieved") or {}
        out: list[FindingCandidate] = []
        for save in achieved.get("damaged_saves") or []:
            path = str(save.get("path") or "")
            what = _WHAT.get(str(save.get("problem")))
            if not path or what is None or path in self._seen:
                continue
            self._seen.add(path)
            rewritten = save.get("after_restart") == "rewritten"
            after = "dosyayı baştan yazdı" if rewritten else "dosyayı onarmadı"
            out.append(
                FindingCandidate(
                    rule_id=RULE,
                    title=f"Uygulama arka planda kapatılınca dosyası {what}: {path}",
                    category=FindingCategory.STABILITY,
                    confidence=Confidence.POSSIBLE if save["problem"] == "missing" else Confidence.LIKELY,
                    fingerprint_key=f"save|{path}",
                    description=(
                        f"Uygulama açıkken `{path}` sağlamdı ({save.get('bytes_before')} bayt). Arka plana "
                        f"alınıp süreci öldürülünce dosya {what}; yeniden açılan uygulama {after} "
                        f"({save.get('bytes_after')} bayt). Sistem bellek açmak için arka plandaki "
                        "uygulamayı her an kapatabilir; kullanıcının kaydı böyle kaybolur. Önce geçici "
                        "dosyaya yazıp sonra adını değiştirin (Android'de `AtomicFile`)."
                    ),
                    related_seqs=(event.seq,),
                    evidence_requests=("screenshot_now",),
                    extra=dict(save),
                )
            )
        return out
