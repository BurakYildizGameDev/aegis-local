"""Sürücü app_start bildirimlerinin SlowStartOracle'a ulaşması testleri."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from aegis.core.clock import FakeClock
from aegis.core.config import default_config_dir
from aegis.core.findings import Confidence, Severity
from aegis.core.severity import load_severity_rules
from aegis.drivers.fake.app_model import FakeAppModel
from aegis.drivers.fake.driver import FakeDriver
from aegis.oracles.slow_start import SlowStartOracle

from .helpers import config, run_fake

CALM: dict[str, Any] = {
    "app_id": "com.t",
    "start": "home",
    "screens": {
        "home": {"elements": [{"id": "go", "type": "button", "goto": "two"}]},
        "two": {"elements": [{"id": "x", "type": "button"}]},
    },
}


class _AppStartDriver(FakeDriver):
    """drain_notices üzerinden sıradaki app_start bildirimlerini veren sahte sürücü."""

    def __init__(self, model: FakeAppModel, clock: FakeClock, notices: list[dict[str, Any]]) -> None:
        super().__init__(model, clock)
        self._pending_notices = list(notices)

    def drain_notices(self) -> list[dict[str, Any]]:
        if not self._pending_notices:
            return []
        return [self._pending_notices.pop(0)]


def test_app_start_notices_reach_slow_start_oracle(tmp_path: Path) -> None:
    """Üç COLD 6000 ms sürücü bildirimi technical olayı olup tek düşük önem PERF-START-001 üretir."""
    model = FakeAppModel.model_validate(CALM)
    notice: dict[str, Any] = {"name": "app_start", "state": "COLD", "total_ms": 6000}
    driver = _AppStartDriver(model, FakeClock(), [dict(notice) for _ in range(3)])
    severity = load_severity_rules(default_config_dir() / "severity_rules.yaml")

    result, events, _ = run_fake(
        tmp_path,
        model,
        driver=driver,
        oracles=[SlowStartOracle()],
        cfg=config(duration_s=5),
        severity=severity,
    )

    app_starts = [e for e in events if e.kind == "technical" and e.data.get("name") == "app_start"]
    assert len(app_starts) == 3
    assert all(
        e.data == {"name": "app_start", "state": "COLD", "total_ms": 6000, "source": "driver"}
        for e in app_starts
    )
    assert len(result.findings) == 1
    finding = result.findings[0]
    assert finding.rule_id == "PERF-START-001"
    assert finding.severity is Severity.LOW
    assert finding.confidence is Confidence.POSSIBLE
