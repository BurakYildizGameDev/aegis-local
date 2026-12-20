"""Orkestratör testleri için küçük kurulum yardımcıları."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from aegis.core.clock import FakeClock
from aegis.core.config import RunConfig
from aegis.core.events import EventReader, EventWriter, RunEvent
from aegis.core.findings import Severity
from aegis.core.models import Platform, TargetSpec
from aegis.core.network import NetworkCapture
from aegis.core.seeds import RunContext
from aegis.core.severity import SeverityRules
from aegis.drivers.base import BaseDriver
from aegis.drivers.fake.app_model import FakeAppModel
from aegis.drivers.fake.driver import FakeDriver
from aegis.drivers.rpc.client import RpcDriverClient
from aegis.drivers.rpc.server import RpcDriverServer
from aegis.engine.orchestrator import Orchestrator, RunResult
from aegis.engine.payloads import PayloadLibrary
from aegis.engine.strategies.base import ExplorationStrategy
from aegis.engine.strategies.random_walk import RandomWalk
from aegis.oracles.base import Oracle
from aegis.oracles.crash import CrashOracle

RULES = SeverityRules({"STAB-CRASH-*": Severity.HIGH})


def config(**run: Any) -> RunConfig:
    return RunConfig.model_validate({"run": {"duration_s": 30, "settle_ms": 100, **run}})


def run_fake(
    tmp_path: Path,
    model: FakeAppModel | dict[str, Any],
    *,
    seed: int = 1,
    cfg: RunConfig | None = None,
    driver: BaseDriver | None = None,
    strategy: ExplorationStrategy | None = None,
    oracles: list[Oracle] | None = None,
    report_hook: Any = None,
    name: str = "events.jsonl",
    on_orchestrator: Any = None,
    payloads: PayloadLibrary | None = None,
    evidence_root: Path | None = None,
    replay: Any = None,
    severity: SeverityRules | None = None,
    capture: NetworkCapture | None = None,
    static: Any = None,
    surface: Any = None,
) -> tuple[RunResult, list[RunEvent], Orchestrator]:
    clock = driver.clock if isinstance(driver, FakeDriver) else FakeClock()
    app = model if isinstance(model, FakeAppModel) else FakeAppModel.model_validate(model)
    drv = driver or FakeDriver(app, clock)
    rpc_server: RpcDriverServer | None = None
    if os.environ.get("AEGIS_TEST_RPC") == "1" and driver is None:
        artifact = tmp_path / "model.yaml"
        artifact.write_text("{}", encoding="utf-8")
        rpc_server = RpcDriverServer(
            drv, "test-token-" + "x" * 24, share_dir=tmp_path, work_dir=tmp_path / "rpc-work"
        )
        port = rpc_server.start()
        rpc_server.serve_in_thread()
        remote = RpcDriverClient("127.0.0.1", port, "test-token-" + "x" * 24, timeout_s=2, share_dir=tmp_path)
        remote.connect()
        remote.served_driver = drv  # type: ignore[attr-defined]  # testler sürücünün iç durumuna bakabilsin
        drv = remote
    path = tmp_path / name
    with EventWriter(path, clock) as writer:
        orch = Orchestrator(
            driver=drv,
            oracles=oracles if oracles is not None else [CrashOracle()],
            strategy=strategy or RandomWalk(drv.capabilities()),
            ctx=RunContext(seed, clock),
            writer=writer,
            config=cfg or config(),
            severity=severity or RULES,
            target=TargetSpec(artifact_path=Path("model.yaml"), platform=Platform.FAKE),
            report_hook=report_hook,
            payloads=payloads,
            evidence_root=evidence_root,
            replay=replay,
            capture=capture,
            static=static,
            surface=surface,
        )
        if on_orchestrator is not None:
            on_orchestrator(orch)
        try:
            result = orch.run()
        finally:
            if isinstance(drv, RpcDriverClient):
                drv.close()
            if rpc_server is not None:
                rpc_server.shutdown()
    return result, list(EventReader(path)), orch
