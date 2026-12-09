"""Arayüzlerin varsayılan davranışları ve minimal uygulamaların sözleşmeyi karşılaması."""

from __future__ import annotations

import random
from pathlib import Path

import pytest

from aegis.core.canary import CanaryHit, CanaryInfo
from aegis.core.clock import Clock, FakeClock
from aegis.core.config import RunConfig
from aegis.core.events import RunEvent
from aegis.core.findings import FindingCandidate
from aegis.core.models import (
    Action,
    ActionResult,
    AppInfo,
    Capability,
    DeviceEvent,
    DeviceInfo,
    NetworkSpec,
    Platform,
    PreflightReport,
    ResetLevel,
    ScreenState,
    TargetSpec,
    TelemetrySnapshot,
)
from aegis.drivers.base import UNSUPPORTED, BaseDriver
from aegis.engine.strategies.base import BudgetView, ExplorationStrategy, ScreenGraphView
from aegis.oracles.base import CanaryLookup, Oracle, OracleContext

from .core.factories import ACTION, SCREEN


class MiniDriver(BaseDriver):
    platform = Platform.FAKE

    def capabilities(self) -> frozenset[Capability]:
        return frozenset({Capability.TAP, Capability.UI_TREE})

    def preflight(self) -> PreflightReport:
        return PreflightReport(checks=())

    def device_info(self) -> DeviceInfo:
        return DeviceInfo(
            platform=Platform.FAKE,
            device_id="fake",
            os_version="0",
            screen_width=1,
            screen_height=1,
            is_emulator=True,
        )

    def setup(self, target: TargetSpec, network: NetworkSpec | None) -> AppInfo:
        return AppInfo(app_id="fake")

    def launch(self) -> None:
        return None

    def reset_app_state(self, level: ResetLevel) -> None:
        return None

    def teardown(self) -> None:
        return None

    def get_screen(self) -> ScreenState:
        return SCREEN

    def capture_screenshot(self, dest: Path) -> Path:
        return dest

    def collect_telemetry(self) -> TelemetrySnapshot:
        return TelemetrySnapshot(timestamp=0, process_alive=True, pid=1, in_foreground=True)

    def drain_events(self) -> list[DeviceEvent]:
        return []

    def perform(self, action: Action) -> ActionResult:
        return ActionResult(
            action_id=action.action_id, ok=False, error_code=UNSUPPORTED, started_at=0, ended_at=0
        )


def test_driver_defaults() -> None:
    driver = MiniDriver()
    assert driver.watch_strings(("AGC-1",)) is None  # varsayılan no-op (ADR 0017)
    assert driver.supports(Capability.TAP)
    assert not driver.supports(Capability.TAP, Capability.ROTATE)
    assert driver.perform(ACTION).error_code == "UNSUPPORTED"


def test_driver_is_abstract() -> None:
    with pytest.raises(TypeError):
        BaseDriver()  # type: ignore[abstract]


class MiniRegistry:
    def find(self, text: str) -> list[CanaryHit]:
        i = text.find("AGC-")
        return [] if i < 0 else [CanaryHit(canary=text[i : i + 6], start=i, end=i + 6)]

    def info(self, canary: str) -> CanaryInfo | None:
        return None


class MiniContext:
    def __init__(self) -> None:
        self.config = RunConfig()
        self.clock: Clock = FakeClock()
        self.app_id: str | None = "com.aegis.target"

    def recent_events(self, kinds: set[str], window_s: float) -> list[RunEvent]:
        return []

    def recent_actions(self, n: int) -> list[Action]:
        return []

    def canary_registry(self) -> CanaryLookup:
        return MiniRegistry()


class EchoOracle(Oracle):
    rule_ids = ("TEST-001",)

    def on_event(self, ctx: OracleContext, event: RunEvent) -> list[FindingCandidate]:
        return (
            []
            if not ctx.canary_registry().find(str(event.data))
            else [
                FindingCandidate(
                    rule_id="TEST-001",
                    title="t",
                    category="privacy",
                    confidence="confirmed",
                    fingerprint_key="k",
                    description="d",
                    related_seqs=(event.seq,),
                )
            ]
        )


def test_oracle_contract() -> None:
    ctx: OracleContext = MiniContext()
    oracle = EchoOracle()
    assert oracle.required_capabilities == frozenset()
    assert oracle.finalize(ctx) == []
    hit = RunEvent(seq=7, ts=0, kind="device_event", data={"raw": "x AGC-12"})
    assert [c.related_seqs for c in oracle.on_event(ctx, hit)] == [(7,)]
    assert oracle.on_event(ctx, RunEvent(seq=8, ts=0, kind="telemetry", data={})) == []


class FirstElement(ExplorationStrategy):
    name = "first"

    def next_action(
        self, screen: ScreenState, graph: ScreenGraphView, rng: random.Random, budget: BudgetView
    ) -> Action | None:
        if budget.remaining_s <= 0 or not screen.elements:
            return None
        return ACTION


class Graph:
    def visit_count(self, screen_hash: str) -> int:
        return 0

    def tried_count(self, screen_hash: str, element_id: str) -> int:
        return 0


class Budget:
    def __init__(self, remaining: float) -> None:
        self.remaining_s = remaining
        self.actions_done = 0


def test_strategy_contract() -> None:
    strategy = FirstElement()
    assert strategy.next_action(SCREEN, Graph(), random.Random(1), Budget(10)) == ACTION
    assert strategy.next_action(SCREEN, Graph(), random.Random(1), Budget(0)) is None
    assert (
        strategy.on_result(ACTION, ActionResult(action_id="A", ok=True, started_at=0, ended_at=0), SCREEN)
        is None
    )
