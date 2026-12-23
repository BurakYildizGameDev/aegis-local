from __future__ import annotations

import json
from pathlib import Path

import pytest

from aegis.core.clock import FakeClock
from aegis.core.events import EventReader, EventWriter
from aegis.core.findings import Confidence, FindingCandidate, FindingCategory, Severity
from aegis.core.severity import SeverityRules
from aegis.engine.findings_manager import FindingsManager

RULES = SeverityRules({"STAB-CRASH-001": Severity.HIGH, "STAB-ANR-001": Severity.MEDIUM})


def cand(key: str = "k", rule: str = "STAB-CRASH-001") -> FindingCandidate:
    return FindingCandidate(
        rule_id=rule,
        title="t",
        category=FindingCategory.STABILITY,
        confidence=Confidence.CONFIRMED,
        fingerprint_key=key,
        description="d",
        related_seqs=(1,),
        cwe="CWE-248",
    )


def test_dedup_counts_occurrences(tmp_path: Path) -> None:
    path = tmp_path / "e.jsonl"
    with EventWriter(path, FakeClock()) as writer:
        manager = FindingsManager(writer, RULES, master_seed=7, max_findings=10)
        first = manager.submit(cand(), seq=5, related_action_ids=["A1"], repro_action_ids=["A0", "A1"])
        assert first is not None
        assert first.finding_id == "F-0001"
        assert first.severity is Severity.HIGH  # şiddet tablodan (ADR 0006)
        assert first.repro is not None
        assert first.repro.action_ids == ("A0", "A1")
        assert first.repro.replay_command == "aegis replay <run_dir> --until F-0001"
        for seq in range(6, 15):
            assert manager.submit(cand(), seq=seq) is None
        second = manager.submit(cand("other", "STAB-ANR-001"), seq=20)
        assert second is not None
        assert second.finding_id == "F-0002"
    assert [(f.finding_id, f.occurrences) for f in manager.findings] == [("F-0001", 10), ("F-0002", 1)]
    events = [e.data for e in EventReader(path)]
    assert sum(1 for d in events if d["new"]) == 2
    assert events[-2] == {
        "new": False,
        "finding_id": "F-0001",
        "fingerprint": first.fingerprint,
        "occurrences": 10,
        "seq": 14,
    }


def test_max_findings(tmp_path: Path) -> None:
    path = tmp_path / "e.jsonl"
    with EventWriter(path, FakeClock()) as writer:
        manager = FindingsManager(writer, RULES, master_seed=1, max_findings=1)
        assert manager.submit(cand("a"), 1) is not None
        assert manager.submit(cand("b"), 2) is None
        assert manager.submit(cand("c"), 3) is None
        assert manager.submit(cand("a"), 4) is None  # tekrar sayılmaya devam eder
    assert manager.dropped == 2
    kinds = [json.loads(line)["kind"] for line in path.read_text(encoding="utf-8").splitlines()]
    assert kinds == ["finding", "technical", "finding"]
    assert manager.findings[0].occurrences == 2


def test_unknown_rule_is_an_error(tmp_path: Path) -> None:
    with EventWriter(tmp_path / "e.jsonl", FakeClock()) as writer:
        manager = FindingsManager(writer, RULES, master_seed=1, max_findings=5)
        with pytest.raises(KeyError, match="NOPE-1"):
            manager.submit(cand(rule="NOPE-1"), 1)


def test_other_messages_of_the_same_crash_are_kept_once(tmp_path: Path) -> None:
    """Ölçüldü (T03, tohum 84): aynı satırın iki farklı istisnası tek bulguda birleşti, ilki yazıyordu."""
    path = tmp_path / "e.jsonl"

    def crash(message: str) -> FindingCandidate:
        return cand().model_copy(update={"message": message, "description": message})

    with EventWriter(path, FakeClock()) as writer:
        manager = FindingsManager(writer, RULES, master_seed=7, max_findings=10)
        for text in (
            "Can not perform this action after onSaveInstanceState",
            "Fragment EditorFragment{c2aee64} (13ce3fce-cba2-47d7-bee7-c9220b64c0f9) not attached",
            "Fragment EditorFragment{77ab012} (aa03fce1-1111-47d7-bee7-c9220b64c0f9) not attached",
            "Can not perform this action after onSaveInstanceState",
        ):
            manager.submit(crash(text), seq=5)
        (found,) = manager.findings
        assert found.occurrences == 4
        assert found.other_messages == (
            "Fragment EditorFragment{c2aee64} (13ce3fce-cba2-47d7-bee7-c9220b64c0f9) not attached",
        )
        for word in ("a", "b", "c", "d", "e", "f", "g"):
            manager.submit(crash(f"mesaj {word}" + "x" * 900), seq=6)
        assert len(manager.findings[0].other_messages) == 5
        assert max(map(len, manager.findings[0].other_messages)) == 300
    written = [e.data for e in EventReader(path) if "other_messages" in e.data]
    assert len(written) == 5  # yalnızca değişince yazılır
