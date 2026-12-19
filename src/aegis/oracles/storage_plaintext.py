"""Depolamada düz metin oracle'ı — TDD-1 §8.4, §10; TDD-2 §6.11; ADR 0010.

Motor uygulama depolamasını (yetenek varsa) tarar ve sonucu `storage_scan` olayı olarak yazar; her
eşleşme izlenen bir değerin (canary / setup flow sırrı) bir dosyada düz metin bulunduğunu gösterir:

| Durum | Kural |
|---|---|
| Parola canary'si ya da setup flow sırrı | PRIV-STORE-001 |
| Diğer canary'ler (uygulamanın veriyi saklaması doğal olabilir: bilgi) | PRIV-STORE-002 |

Şifreli depolamada (EncryptedSharedPreferences, SQLCipher) değer düz görünmez → bulgu yoktur.
Aynı dosyadaki aynı değer sonraki taramalarda yeniden raporlanmaz. Parmak izi: kural + depo türü
(prefs/db/files) + canary tipi.
"""

from __future__ import annotations

from typing import ClassVar

from aegis.core.events import RunEvent
from aegis.core.findings import Confidence, FindingCandidate, FindingCategory
from aegis.core.models import Capability
from aegis.oracles.base import Oracle, OracleContext

RULE_PASSWORD = "PRIV-STORE-001"
RULE_OTHER = "PRIV-STORE-002"

_STORE_NAMES = {
    "prefs": "SharedPreferences",
    "db": "veritabanı",
    "files": "uygulama dosyası",
    "registry": "kayıt defteri",
}


class StoragePlaintextOracle(Oracle):
    rule_ids: ClassVar[tuple[str, ...]] = (RULE_PASSWORD, RULE_OTHER)
    required_capabilities: ClassVar[frozenset[Capability]] = frozenset({Capability.APP_STORAGE_READ})

    def __init__(self) -> None:
        self._seen: set[tuple[str, str]] = set()

    def on_event(self, ctx: OracleContext, event: RunEvent) -> list[FindingCandidate]:
        if event.kind != "storage_scan":
            return []
        out: list[FindingCandidate] = []
        for hit in (event.data.get("scan") or {}).get("hits") or []:
            value = str(hit.get("value") or "")
            path = str(hit.get("path") or "")
            if not value or (path, value) in self._seen:
                continue
            self._seen.add((path, value))
            info = ctx.canary_registry().info(value)
            kind = info.kind if info is not None else "other"
            origin = info.origin if info is not None else "unknown"
            rule = RULE_PASSWORD if kind == "password" else RULE_OTHER
            store = str(hit.get("store") or "other")
            location = str(hit.get("location") or "")
            shown = info.canary if info is not None else value
            what = "Parola" if rule == RULE_PASSWORD else "Kullanıcı girdisi"
            source = "setup flow sırrı" if origin == "setup_flow" else f"{kind} canary'si"
            out.append(
                FindingCandidate(
                    rule_id=rule,
                    title=f"{what} {_STORE_NAMES.get(store, 'depolama')} içinde düz metin: {path}",
                    category=FindingCategory.PRIVACY,
                    confidence=Confidence.CONFIRMED,
                    fingerprint_key=f"{rule}|{store}|{kind}",
                    description=(
                        f"Alana girilen {source} ({shown}) uygulama depolamasında şifrelenmeden bulundu: "
                        f"{path}{f' ({location})' if location else ''}. Alıntı (değer maskeli): "
                        f"{str(hit.get('excerpt') or '')[:200]!r}. Yedekleme, root ya da başka bir açıkla "
                        "dosyaya erişen biri değeri doğrudan okuyabilir."
                    ),
                    related_seqs=(event.seq,),
                    evidence_requests=(),
                    cwe="CWE-312" if rule == RULE_PASSWORD else None,
                    masvs="MASVS-STORAGE-1",
                    extra={
                        "channel": store,
                        "path": path,
                        "location": location,
                        "canary": shown,
                        "kind": kind,
                        "origin": origin,
                        "input_action_id": info.action_id if info is not None else None,
                    },
                )
            )
        return out
