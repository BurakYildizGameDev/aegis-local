"""Canary sızıntısı (sistem logu) oracle'ı — TDD-1 §8.4, §10; TDD-2 §6.7; ADR 0010.

Sürücü, motorun `watch_strings` ile bildirdiği değerleri (canary'ler ve setup flow sırları) cihazın
sistem loglarında arar ve eşleşmeyi `LOG_MATCH` cihaz olayı olarak verir. Bu oracle eşleşmeyi kayıt
defterinden (`CanaryLookup`) türüne göre sınıflar:

| Durum | Kural |
|---|---|
| Satır hedef uygulamanın sürecinden değil (ör. sistemin girdi yöntemi servisi) | PRIV-LOG-003 |
| Parola canary'si ya da setup flow sırrı | PRIV-LOG-001 |
| Diğer canary'ler (e-posta, serbest metin…) | PRIV-LOG-002 |

Parmak izi: kural + kanal + canary tipi (TDD-1 §6.6). Aynı parolanın birçok kez loglanması tek
bulgudur; sayısı `occurrences`'a yansır.
"""

from __future__ import annotations

from typing import ClassVar

from aegis.core.events import RunEvent
from aegis.core.findings import Confidence, FindingCandidate, FindingCategory
from aegis.oracles.base import Oracle, OracleContext

RULE_PASSWORD = "PRIV-LOG-001"
RULE_OTHER = "PRIV-LOG-002"
RULE_FOREIGN = "PRIV-LOG-003"
EVIDENCE = ("log_window:-3s:+1s",)

_TITLES = {
    RULE_PASSWORD: "Parola sistem loguna yazılıyor",
    RULE_OTHER: "Kullanıcı girdisi sistem loguna yazılıyor",
    RULE_FOREIGN: "Kullanıcı girdisi başka bir sistem sürecinin logunda",
}
# Windows kanalları (ADR 0044 §4); Android LOG_MATCH olaylarında `channel` yoktur ("log").
_CHANNEL_NAMES = {
    "debug_output": "hata ayıklama çıktısı (OutputDebugString)",
    "eventlog": "Windows Event Log",
}


class CanaryLeakOracle(Oracle):
    rule_ids: ClassVar[tuple[str, ...]] = (RULE_PASSWORD, RULE_OTHER, RULE_FOREIGN)

    def on_event(self, ctx: OracleContext, event: RunEvent) -> list[FindingCandidate]:
        if event.kind != "device_event":
            return []
        device = event.data.get("event") or {}
        if device.get("type") != "log_match":
            return []
        meta = device.get("metadata") or {}
        value = str(meta.get("value") or "")
        if not value:
            return []
        info = ctx.canary_registry().info(value)
        kind = info.kind if info is not None else "other"
        origin = info.origin if info is not None else "unknown"
        own = bool(meta.get("own", True))
        if not own:
            rule = RULE_FOREIGN
        elif kind == "password":
            rule = RULE_PASSWORD
        else:
            rule = RULE_OTHER
        tag = str(meta.get("tag") or "")
        channel = str(meta.get("channel") or "log")
        channel_name = _CHANNEL_NAMES.get(channel)
        line = str(device.get("raw") or device.get("summary") or "")[:300]
        shown = info.canary if info is not None else value
        source = "setup flow sırrı" if origin == "setup_flow" else f"{kind} canary'si"
        where = "hedef uygulamanın" if own else "hedef uygulamaya ait olmayan bir sürecin"
        return [
            FindingCandidate(
                rule_id=rule,
                title=f"{_TITLES[rule]} ({tag or 'etiketsiz'})"
                + (f" — {channel_name}" if channel_name else ""),
                category=FindingCategory.PRIVACY,
                confidence=Confidence.CONFIRMED,
                fingerprint_key=f"{rule}|{channel}|{kind}",
                description=(
                    f"Alana girilen {source} ({shown}) {where} {channel_name or 'log'} satırında göründü"
                    f"{f' (etiket {tag})' if tag else ''}: {line!r}. Sistem logları aynı cihazdaki "
                    "yetkili araçlarca okunabilir ve hata raporlarına eklenir; hassas veri loglanmamalı."
                ),
                related_seqs=(event.seq,),
                evidence_requests=EVIDENCE,
                cwe="CWE-532",
                masvs="MASVS-STORAGE-2",
                extra={
                    "channel": channel,
                    "tag": tag,
                    "own_process": own,
                    "canary": shown,
                    "kind": kind,
                    "origin": origin,
                    "input_action_id": info.action_id if info is not None else None,
                },
            )
        ]
