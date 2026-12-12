"""Dışa açık ContentProvider oracle'ı — TDD-2 §9.3, §11 (CMP-PROV-001), ADR 0028.

Bileşen fuzzer'ı izin korumasız provider'ı başka bir uygulama gibi sorgular. Sonuç `action_performed`
olayındadır; neyin kanıt sayıldığına `core.provider_probe` karar verir. Raporda yalnızca satır sayısı ve
sütun adları görünür: uygulamanın verisi rapora kopyalanmaz.

Statik kural (STATIC-AND-007) provider'ın açık olduğunu söyler; bu kural gerçekten veri verdiğini kanıtlar.
İki bulgu `link_key` ile birbirine bağlanır.
"""

from __future__ import annotations

from typing import Any, ClassVar

from aegis.core.events import RunEvent
from aegis.core.findings import Confidence, FindingCandidate, FindingCategory, component_link
from aegis.core.provider_probe import provider_leak
from aegis.oracles.base import Oracle, OracleContext

RULE = "CMP-PROV-001"
MAX_COLUMNS = 12


class ProviderLeakOracle(Oracle):
    rule_ids: ClassVar[tuple[str, ...]] = (RULE,)

    def on_event(self, ctx: OracleContext, event: RunEvent) -> list[FindingCandidate]:
        component: dict[str, Any] = event.data.get("component") or {}
        if event.kind != "action_performed" or component.get("kind") != "provider":
            return []
        result = event.data.get("result") or {}
        achieved = result.get("achieved") or {}
        channel = provider_leak(component.get("probe") or {}, achieved) if result.get("ok") else None
        if channel is None:
            return []
        name = str(component.get("name"))
        short = name.rsplit(".", 1)[-1]
        entered = component.get("input")
        columns = [str(c) for c in achieved.get("columns") or ()]
        shown = ", ".join(columns[:MAX_COLUMNS]) + (" …" if len(columns) > MAX_COLUMNS else "")
        title, text, cwe = {
            "data": (
                f"Dışa açık provider veri döndürüyor: {short}",
                f"{achieved.get('rows')} satır döndü (sütunlar: {shown}). Cihazdaki her uygulama bu veriyi "
                "izinsiz okuyabilir. Gerekmiyorsa `exported=false` yapın, gerekiyorsa `signature` düzeyli "
                "bir okuma izni ekleyin.",
                "CWE-926",
            ),
            "sql": (
                f"Dışa açık provider'da SQL enjeksiyonu: {short}",
                "Sorgu, istenen tablo yerine veritabanının şemasını döndürdü: `projection` değeri "
                "denetlenmeden SQL'e konuyor. Cihazdaki her uygulama veritabanındaki bütün tabloları "
                "okuyabilir. `SQLiteQueryBuilder` ile `setProjectionMap` ve `setStrict(true)` kullanın.",
                "CWE-89",
            ),
            "file": (
                f"Dışa açık provider klasör dışındaki dosyayı açıyor: {short}",
                "Uygulamanın klasörü dışındaki bir sistem dosyası okundu: dosya adındaki `..` denetlenmiyor. "
                "Cihazdaki her uygulama, uygulamanın okuyabildiği her dosyayı (veritabanı, oturum bilgisi) "
                "alabilir. `openFile` içinde yolun `canonicalPath` değerini izinli klasörle karşılaştırın.",
                "CWE-22",
            ),
        }[channel]
        return [
            FindingCandidate(
                rule_id=RULE,
                title=title,
                category=FindingCategory.DYNAMIC_SECURITY,
                confidence=Confidence.CONFIRMED,
                fingerprint_key=f"{name}|{channel}",
                description=f"`{name}` şu istekle sorgulandı: {entered}. {text}",
                related_seqs=(event.seq,),
                cwe=cwe,
                masvs="MASVS-PLATFORM-1",
                origin="component",
                link_key=component_link(name),
                extra={"channel": channel, "component": component},
            )
        ]
