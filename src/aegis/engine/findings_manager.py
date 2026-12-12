"""Bulgu yöneticisi — TDD-2 §5, ADR 0006, ADR 0013.

aday → parmak izi → tekilleştirme → şiddet (severity_rules.yaml) → `finding` olayı.

Olay biçimi (rapor yalnızca bunlardan türetilir, ADR 0003):
    {"new": true,  "finding": {...Finding}}                       ilk görülme
    {"new": false, "finding_id": "F-0001", "fingerprint": "...",  tekrar
     "occurrences": 3, "seq": 41}
`repro.replay_command` koşu dizinine bağlı olmasın diye `<run_dir>` yer tutucusu içerir; rapor
üretici gerçek yolu yazar (aynı tohumla iki koşunun events.jsonl'ı bayt bayt aynı kalır).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from aegis.core.events import EventWriter
from aegis.core.findings import Finding, FindingCandidate, ReproInfo
from aegis.core.fingerprint import fingerprint
from aegis.core.severity import SeverityRules

RUN_DIR_PLACEHOLDER = "<run_dir>"


@dataclass
class _Entry:
    finding: Finding
    occurrences: int


class FindingsManager:
    def __init__(
        self, writer: EventWriter, severity: SeverityRules, master_seed: int, max_findings: int
    ) -> None:
        self._writer = writer
        self._severity = severity
        self._master_seed = master_seed
        self._max_findings = max_findings
        self._entries: dict[str, _Entry] = {}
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
        if entry is not None:
            entry.occurrences += 1
            self._writer.write(
                "finding",
                {
                    "new": False,
                    "finding_id": entry.finding.finding_id,
                    "fingerprint": fp,
                    "occurrences": entry.occurrences,
                    "seq": seq,
                },
            )
            return None
        if len(self._entries) >= self._max_findings:
            if self.dropped == 0:
                self._writer.write("technical", {"name": "max_findings_reached", "limit": self._max_findings})
            self.dropped += 1
            return None
        finding_id = f"F-{len(self._entries) + 1:04d}"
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
        )
        self._entries[fp] = _Entry(finding, 1)
        self._order.append(fp)
        self._writer.write("finding", {"new": True, "finding": finding.model_dump(mode="json")})
        return finding

    @property
    def findings(self) -> tuple[Finding, ...]:
        return tuple(
            self._entries[fp].finding.model_copy(update={"occurrences": self._entries[fp].occurrences})
            for fp in self._order
        )
