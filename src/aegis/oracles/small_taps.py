"""Küçük dokunma alanı oracle'ı — ADR 0097 (UX-A11Y-002).

Motor (`engine.small_taps`) koşu sonunda 48 dp'den küçük dokunulabilir öğeleri tek `small_taps` olayında
bildirir. Uygulama başına tek bulgu üretilir, en küçük öğeler önce yazılır.
"""

from __future__ import annotations

from typing import Any, ClassVar

from aegis.core.events import RunEvent
from aegis.core.findings import Confidence, FindingCandidate, FindingCategory
from aegis.oracles.base import Oracle, OracleContext

RULE = "UX-A11Y-002"
SHOWN = 10


class SmallTapsOracle(Oracle):
    rule_ids: ClassVar[tuple[str, ...]] = (RULE,)

    def on_event(self, ctx: OracleContext, event: RunEvent) -> list[FindingCandidate]:
        if event.kind != "technical" or event.data.get("name") != "small_taps":
            return []
        items = sorted(event.data.get("items") or [], key=_size)
        if not items:
            return []
        total = int(event.data.get("total") or len(items))
        buttons = max(total, sum(int(i.get("count") or 1) for i in items))
        listed = "; ".join(_describe(i) for i in items[:SHOWN])
        more = f"; ve {total - SHOWN} yer daha" if total > SHOWN else ""
        return [
            FindingCandidate(
                rule_id=RULE,
                title=f"Küçük dokunma alanı: {buttons} öğe",
                category=FindingCategory.STABILITY,
                confidence=Confidence.LIKELY,
                fingerprint_key="small-taps",
                description=(
                    "Google dokunulan öğelerin en az 48×48 dp olmasını öneriyor; daha küçüğüne parmakla "
                    f"isabet ettirmek zordur. Öğeler: {listed}{more}. `minWidth`/`minHeight`, iç boşluk "
                    "ya da Compose'da `Modifier.minimumInteractiveComponentSize()` ile büyütün. "
                    "`TouchDelegate` ile genişletilmiş alan ekran ağacında görünmez. Bu denetim tek bir "
                    "kuraldır; erişilebilirlik mevzuatına uygunluğu göstermez."
                ),
                related_seqs=(event.seq,),
                extra={"total": total, "buttons": buttons, "items": items},
            )
        ]


def _size(item: dict[str, Any]) -> tuple[int, int]:
    width, height = int(item.get("width_dp") or 0), int(item.get("height_dp") or 0)
    return min(width, height), width * height


def _describe(item: dict[str, Any]) -> str:
    name = str(item.get("resource_id") or "").rsplit("/", 1)[-1]
    kind = str(item.get("class_name") or "").rsplit(".", 1)[-1]
    count = int(item.get("count") or 1)
    alike = f", aynı yerde {count} öğe" if count > 1 else ""
    size = f"{item.get('width_dp')}×{item.get('height_dp')} dp"
    return f"{item.get('window_name')}: {name or kind} ({size}{alike})"
