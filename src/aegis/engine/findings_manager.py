"""Bulgu yöneticisi — TDD-2 §5, ADR 0006, ADR 0013.

aday → parmak izi → tekilleştirme → şiddet (severity_rules.yaml) → `finding` olayı.

Olay biçimi (rapor yalnızca bunlardan türetilir, ADR 0003):
    {"new": true,  "finding": {...Finding}}                       ilk görülme
    {"new": false, "finding_id": "F-0001", "fingerprint": "...",  tekrar
     "occurrences": 3, "seq": 41}
      + değiştiyse "origins", "merged", "severity", "linked", "other_messages"  (ADR 0027, 0028)

Birleştirme (ADR 0027): aynı `merge_key`'li adaylar tek bulgudur. İlk görülen kural ve parmak izi kalır,
diğer kural `merged`'e yazılır, şiddet ikisinin yükseğidir (arayüzden de ulaşılan çökme gizlenmesin).
`repro.replay_command` koşu dizinine bağlı olmasın diye `<run_dir>` yer tutucusu içerir; rapor
üretici gerçek yolu yazar (aynı tohumla iki koşunun events.jsonl'ı bayt bayt aynı kalır).
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from aegis.core.events import EventWriter
from aegis.core.findings import Finding, FindingCandidate, MergedRule, ReproInfo, Severity
from aegis.core.fingerprint import fingerprint
from aegis.core.severity import SeverityRules

RUN_DIR_PLACEHOLDER = "<run_dir>"
_SEVERITIES = tuple(Severity)  # en yüksekten en düşüğe
MAX_MESSAGES = 5  # bulgu başına kaydedilen farklı mesaj
MESSAGE_CHARS = 300
_VOLATILE = re.compile(r"\b(?=\w*\d)[0-9a-fA-F][0-9a-fA-F-]{5,}\b|\d+")  # nesne kimliği, uuid, sayı


def _shape(message: str) -> str:
    """Mesajın değişken parçaları (sayı, nesne kimliği) atılmış hâli: "5001" ile "10000" aynı mesajdır."""
    return _VOLATILE.sub("#", message)


@dataclass
class _Entry:
    finding: Finding
    occurrences: int
    messages: set[str] = field(default_factory=set)  # görülen mesaj kalıpları


class FindingsManager:
    def __init__(
        self, writer: EventWriter, severity: SeverityRules, master_seed: int, max_findings: int
    ) -> None:
        self._writer = writer
        self._severity = severity
        self._master_seed = master_seed
        self._max_findings = max_findings
        self._entries: dict[str, _Entry] = {}  # parmak izi (birleştirilenler dahil) → kayıt
        self._groups: dict[str, _Entry] = {}  # merge_key → kayıt
        self._links: dict[str, list[_Entry]] = {}  # link_key → o bileşenin bulguları
        self._order: list[str] = []
        self.dropped = 0  # max_findings aşıldığı için kaydedilmeyen yeni bulgular

    def seen(self, fingerprint: str) -> bool:
        """(A10) Bu parmak izli bulgu bu koşuda görüldü mü (yeni ya da tekrar)? Replay hedefi için."""
        return fingerprint in self._entries

    def submit(
        self,
        candidate: FindingCandidate,
        seq: int,
        related_action_ids: Sequence[str] = (),
        repro_action_ids: Sequence[str] = (),
        *,
        static: bool = False,
    ) -> Finding | None:
        """Yeni bulguysa `Finding` döndürür; tekrar veya sınır aşımında None."""
        fp = fingerprint(candidate.rule_id, candidate.fingerprint_key)
        entry = self._entries.get(fp)
        if entry is None and candidate.merge_key is not None:
            entry = self._groups.get(candidate.merge_key)
        if entry is not None:
            entry.occurrences += 1
            changes = self._merge(entry, candidate, fp)
            self._writer.write(
                "finding",
                {
                    "new": False,
                    "finding_id": entry.finding.finding_id,
                    "fingerprint": entry.finding.fingerprint,
                    "occurrences": entry.occurrences,
                    "seq": seq,
                    **changes,
                },
            )
            return None
        if len(self._order) >= self._max_findings:
            if self.dropped == 0:
                self._writer.write("technical", {"name": "max_findings_reached", "limit": self._max_findings})
            self.dropped += 1
            return None
        finding_id = f"F-{len(self._order) + 1:04d}"
        finding = Finding(
            finding_id=finding_id,
            fingerprint=fp,
            rule_id=candidate.rule_id,
            title=candidate.title,
            category=candidate.category,
            severity=self._severity.severity_for(candidate.rule_id),
            confidence=candidate.confidence,
            description=candidate.description,
            first_seen_seq=seq,
            related_action_ids=tuple(related_action_ids),
            repro=None
            if static  # statik bulgu koşudan bağımsızdır: yeniden oynatılacak zincir yok
            else ReproInfo(
                master_seed=self._master_seed,
                action_ids=tuple(repro_action_ids),
                replay_command=f"aegis replay {RUN_DIR_PLACEHOLDER} --until {finding_id}",
            ),
            cwe=candidate.cwe,
            masvs=candidate.masvs,
            origins=(candidate.origin,) if candidate.origin else (),
            linked=self._linked_ids(candidate.link_key),
        )
        self._entries[fp] = _Entry(finding, 1)
        if candidate.message:
            self._entries[fp].messages.add(_shape(candidate.message))
        self._link(candidate.link_key, self._entries[fp])
        if candidate.merge_key is not None:
            self._groups[candidate.merge_key] = self._entries[fp]
        self._order.append(fp)
        self._writer.write("finding", {"new": True, "finding": finding.model_dump(mode="json")})
        return finding

    def _merge(self, entry: _Entry, candidate: FindingCandidate, fp: str) -> dict[str, Any]:
        """Tekrar görülen bulguya yeni yol/kural ekler; olaya yazılacak değişen alanları döndürür."""
        finding = entry.finding
        update: dict[str, Any] = {}
        if candidate.origin and candidate.origin not in finding.origins:
            update["origins"] = (*finding.origins, candidate.origin)
        if candidate.message and len(finding.other_messages) < MAX_MESSAGES:
            shape = _shape(candidate.message)
            if shape not in entry.messages:
                entry.messages.add(shape)
                update["other_messages"] = (*finding.other_messages, candidate.message[:MESSAGE_CHARS])
        if fp not in self._entries:
            self._entries[fp] = entry
            alias = MergedRule(rule_id=candidate.rule_id, fingerprint=fp, origin=candidate.origin)
            update["merged"] = (*finding.merged, alias)
            severity = self._severity.severity_for(candidate.rule_id)
            if _SEVERITIES.index(severity) < _SEVERITIES.index(finding.severity):
                update["severity"] = severity
        missing = [i for i in self._linked_ids(candidate.link_key) if i != finding.finding_id]
        if any(i not in finding.linked for i in missing):
            update["linked"] = tuple(dict.fromkeys((*finding.linked, *missing)))
        if not update:
            return {}
        entry.finding = finding.model_copy(update=update)
        self._link(candidate.link_key, entry)
        return entry.finding.model_dump(mode="json", include=set(update))

    def _linked_ids(self, key: str | None) -> tuple[str, ...]:
        return tuple(e.finding.finding_id for e in self._links.get(key or "", ()))

    def _link(self, key: str | None, entry: _Entry) -> None:
        """Bağ iki yönlüdür. Olaya yalnızca yeni bulgununki yazılır; rapor üretici tersini kendisi kurar."""
        if key is None:
            return
        group = self._links.setdefault(key, [])
        if any(other is entry for other in group):
            return
        for other in group:
            if entry.finding.finding_id not in other.finding.linked:
                linked = (*other.finding.linked, entry.finding.finding_id)
                other.finding = other.finding.model_copy(update={"linked": linked})
        group.append(entry)

    @property
    def findings(self) -> tuple[Finding, ...]:
        return tuple(
            self._entries[fp].finding.model_copy(update={"occurrences": self._entries[fp].occurrences})
            for fp in self._order
        )
