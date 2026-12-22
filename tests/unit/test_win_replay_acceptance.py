from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from win_replay_acceptance import pick, ratio


def _bulgu(fid: str, rule: str, steps: int) -> dict[str, object]:
    return {"finding_id": fid, "rule_id": rule, "repro": {"action_ids": [f"A{i}" for i in range(steps)]}}


def test_pick_prefers_the_shortest_exploration_crash() -> None:
    bulgular = [
        _bulgu("F-0001", "STAB-CRASH-001", 9),
        _bulgu("F-0002", "STAB-CRASH-002", 4),
        _bulgu("F-0003", "STAB-CRASH-003", 1),  # açılış çökmesi
        _bulgu("F-0004", "CMP-CRASH-001", 1),  # bileşen fazı
        _bulgu("F-0005", "STAB-CRASH-001", 0),
        {"finding_id": "F-0006", "rule_id": "STAB-CRASH-001", "repro": None},
    ]
    secilen = pick(bulgular)
    assert secilen is not None
    assert secilen["finding_id"] == "F-0002"
    assert pick(bulgular[2:]) is None


def test_ratio_reads_replay_output() -> None:
    assert ratio("deneme 1/3: ...\nF-0002: 2/3 denemede yeniden üretildi\n") == (2, 3)
    assert ratio("F-0002: 0/2 denemede yeniden üretildi (1 deneme hatayla yarım kaldı, sayılmadı)") == (0, 2)
    assert ratio("hata: cihaz yok") == (0, 0)
