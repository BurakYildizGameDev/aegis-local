"""Uçtan uca (sahte sürücü): sürücünün bellek dökümü yanıtı sızıntı kuralına ulaşır (ADR 0061).

İkinci kör turda ulaşmıyordu: kuralın birim testi motoru atladığı için bunu göstermedi.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from aegis.core.config import RunConfig
from aegis.core.findings import Confidence, Severity
from aegis.core.models import TelemetrySnapshot
from aegis.core.severity import SeverityRules
from aegis.drivers.fake.driver import FakeDriver
from aegis.oracles.memory_trend import MemoryTrendOracle

from .helpers import run_fake
from .test_a6_scenarios import GATE
from .test_frozen_game import _Tapper


@pytest.mark.parametrize(
    ("answer", "expected"),
    [("app", [Confidence.CONFIRMED]), ("system", []), (None, [Confidence.POSSIBLE])],
)
def test_heap_answer_reaches_the_rule(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, answer: str | None, expected: list[Confidence]
) -> None:
    samples = 0
    told = False
    real = FakeDriver.collect_telemetry

    def telemetry(self: FakeDriver) -> TelemetrySnapshot:
        nonlocal samples
        samples += 1
        metrics = {"activities": min(samples, 5) + 0.0, "activity_records": 1.0, "gc_forced": 1.0}
        return real(self).model_copy(update={"metrics": metrics, "pid": 7})

    def notices(self: FakeDriver) -> list[dict[str, Any]]:
        nonlocal told
        if answer is None or told or samples < 4:
            return []
        told = True  # sürücü bildirimi alınana kadar sırada tutar, bir kez verir
        holder = {"activity": ".Main", "by_app": answer == "app", "count": 3, "path": ["com.x.Keep.all"]}
        counts = {f"held_by_{who}": 3 * (who == answer) for who in ("app", "system")}
        return [{"name": "activity_holders", "pid": 7, "confirmed": True, "holders": [holder], **counts}]

    monkeypatch.setattr(FakeDriver, "collect_telemetry", telemetry)
    monkeypatch.setattr(FakeDriver, "drain_notices", notices)
    cfg: Any = RunConfig.model_validate(
        {
            "run": {"duration_s": 120, "settle_ms": 100, "phases": ["explore"]},
            "evidence": {"enabled": False},
        }
    )
    result, _, _ = run_fake(
        tmp_path,
        GATE,
        strategy=_Tapper(),
        cfg=cfg,
        oracles=[MemoryTrendOracle()],
        severity=SeverityRules({"PERF-MEM-*": Severity.MEDIUM}),
    )
    assert [f.confidence for f in result.findings if f.rule_id == "PERF-MEM-002"] == expected
