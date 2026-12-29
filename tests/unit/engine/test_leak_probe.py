"""Sızıntı şüphesini doğrulama (ADR 0039 eki): şüpheli ekran keşifte yeniden açılıp kapatılır."""

from __future__ import annotations

import random
from pathlib import Path
from typing import Any

import pytest

from aegis.core.clock import FakeClock
from aegis.core.config import RunConfig
from aegis.core.findings import Severity
from aegis.core.models import Action, ActionType, ScreenState, TelemetrySnapshot
from aegis.core.severity import SeverityRules
from aegis.drivers.fake.app_model import FakeAppModel
from aegis.drivers.fake.driver import FakeDriver
from aegis.engine import leak_probe
from aegis.engine.leak_probe import MAX_PROBES, MAX_PROOFS, PROOF_SPAN_S, REOPENS, LeakProbe
from aegis.engine.screen_graph import ScreenGraph
from aegis.engine.strategies.base import BudgetView, ExplorationStrategy, ScreenGraphView
from aegis.oracles.memory_trend import ACTIVITY_LEAK, MemoryTrendOracle

from .helpers import run_fake


def _screen(window: str) -> ScreenState:
    return ScreenState(
        screen_hash=f"s:{window}",
        abstraction_level=1,
        foreground_app="p",
        window_name=window,
        is_target_app=True,
        elements=(),
        captured_at=0.0,
    )


def _sample(retained: int, pid: int = 1, **metrics: float) -> TelemetrySnapshot:
    return TelemetrySnapshot(
        timestamp=0.0,
        process_alive=True,
        pid=pid,
        in_foreground=True,
        metrics={"activities": retained + 1.0, "activity_records": 1.0, "gc_forced": 1.0, **metrics},
    )


def _suspicious() -> LeakProbe:
    probe = LeakProbe()
    probe.observe(_screen("Main"))
    assert probe.on_telemetry(_sample(0)) is None
    probe.observe(_screen("Leaky"))
    probe.observe(_screen("Main"))
    assert probe.on_telemetry(_sample(1)) == {"window": "Leaky", "retained": 1}
    return probe


def test_rarest_window_before_the_growth_is_the_suspect() -> None:
    assert _suspicious().suspect == "Leaky"


def test_no_suspicion_without_growth_gc_or_a_second_window() -> None:
    probe = LeakProbe()
    probe.observe(_screen("Main"))
    assert probe.on_telemetry(_sample(1)) is None  # tek pencere: açılıp kapatılacak bir şey yok
    probe.observe(_screen("Other"))
    assert probe.on_telemetry(_sample(1)) is None
    assert probe.on_telemetry(_sample(2, gc_forced=0.0)) is None
    probe = LeakProbe()
    probe.observe(_screen("Main"))
    probe.on_telemetry(_sample(0))
    probe.observe(_screen("Other"))
    assert probe.on_telemetry(_sample(2)) is None  # oracle bunu zaten sızıntı sayar


def test_probe_ends_when_the_process_changes_or_no_path_is_known() -> None:
    probe = _suspicious()
    probe.on_telemetry(_sample(0, pid=2))
    assert probe.suspect is None
    probe = _suspicious()
    assert probe.next_action(_screen("Main"), ScreenGraph()) is None
    assert probe.suspect is None


def _reopen(probe: LeakProbe) -> None:
    for window in ("Leaky", "Main") * REOPENS:
        probe.observe(_screen(window))


def test_proof_samples_are_taken_at_once_and_a_window_that_did_not_grow_is_cleared() -> None:
    probe = _suspicious()
    assert not probe.wants_sample
    _reopen(probe)
    assert probe.suspect is None
    assert probe.wants_sample
    probe.on_telemetry(_sample(1))
    assert probe.wants_sample
    probe.on_telemetry(_sample(1))
    assert not probe.wants_sample
    probe.on_telemetry(_sample(0))
    probe.observe(_screen("Leaky"))
    probe.observe(_screen("Main"))
    suspect = probe.on_telemetry(_sample(1))
    assert suspect is None or suspect["window"] != "Leaky"


def test_window_is_probed_again_when_the_process_died_before_the_proof() -> None:
    """(T05, tohum 82) Doğrulama bitti, ikinci ölçümden önce başka bir hata süreci öldürdü."""
    probe = _suspicious()
    _reopen(probe)
    probe.on_telemetry(_sample(1))
    probe.on_telemetry(_sample(0, pid=2))
    assert not probe.wants_sample
    probe.observe(_screen("Leaky"))
    probe.observe(_screen("Main"))
    assert probe.on_telemetry(_sample(1, pid=2)) == {"window": "Leaky", "retained": 1}


def test_proof_samples_end_even_if_exploration_ended() -> None:
    probe = _suspicious()
    _reopen(probe)
    for _ in range(2):
        assert probe.wants_sample
        probe.on_telemetry(_sample(3), may_probe=False)
    assert not probe.wants_sample
    probe = LeakProbe()
    probe.observe(_screen("Main"))
    probe.on_telemetry(_sample(0), may_probe=False)
    probe.observe(_screen("Leaky"))
    assert probe.on_telemetry(_sample(1), may_probe=False) is None


def _jump(probe: LeakProbe, pid: int = 1) -> None:
    """Sayı tek ölçümde eşiğe çıkar (sızıntılı ekran döndürülüp kapatıldı)."""
    probe.observe(_screen("Main"))
    probe.on_telemetry(_sample(0, pid=pid))
    probe.observe(_screen("Leaky"))
    probe.observe(_screen("Main"))
    assert probe.on_telemetry(_sample(2, pid=pid)) is None


def test_count_that_reaches_the_threshold_is_measured_again_and_only_once_when_proven() -> None:
    probe = LeakProbe()
    _jump(probe)
    assert probe.wants_sample
    assert probe.wait_s(0.0) == 0
    probe.on_telemetry(_sample(2), may_probe=False)
    assert probe.wait_s(0.0) == PROOF_SPAN_S  # geçici tutma bitsin
    assert probe.wait_s(7.0) == PROOF_SPAN_S - 7  # bellek dökümünün aldığı süre beklemeden düşer
    assert probe.wait_s(60.0) == 0
    probe.on_telemetry(_sample(2), may_probe=False)
    assert not probe.wants_sample
    _jump(probe, pid=2)
    assert not probe.wants_sample


def test_temporary_hold_costs_a_limited_number_of_proofs() -> None:
    probe = LeakProbe()
    taken = 0
    for pid in range(1, MAX_PROOFS + 3):
        _jump(probe, pid)
        taken += probe.wants_sample
        while probe.wants_sample:
            probe.on_telemetry(_sample(0, pid=pid), may_probe=False)
            assert probe.wait_s(0.0) == 0
    assert taken == MAX_PROOFS


def test_total_number_of_probes_is_limited() -> None:
    probe = LeakProbe()
    probe.observe(_screen("Main"))
    probe.on_telemetry(_sample(0))
    for index in range(MAX_PROBES + 2):
        for window in ("Leaky", f"W{index}", "Main"):
            probe.observe(_screen(window))
        probe.on_telemetry(_sample(1))
        probe.abort()
        probe.on_telemetry(_sample(0))
    assert len(probe.probed) == MAX_PROBES


class _LeakyDriver(FakeDriver):
    """Kapatılan her `leaky` ekranını bellekte tutar (`leaks`) ya da yalnız sonuncusunu (`leaks=False`)."""

    leaks = True
    closed = 0
    _was = ""

    def get_screen(self) -> ScreenState:
        screen = super().get_screen()
        if self._was == ".Leaky" and screen.window_name != ".Leaky":
            self.closed += 1
        self._was = screen.window_name
        return screen

    def collect_telemetry(self) -> TelemetrySnapshot:
        self.get_screen()  # cihazda sayı, ekran kapanır kapanmaz artar
        held = self.closed if self.leaks else min(self.closed, 1)
        extra = {"activities": held + 1.0, "activity_records": 1.0, "gc_forced": 1.0}
        return super().collect_telemetry().model_copy(update={"metrics": extra})


class _OpensLeakOnce(ExplorationStrategy):
    """Sızıntılı ekranı bir kez, ötekileri sırayla açar; açılan ekrandan geri döner."""

    name = "opens_leak_once"
    turn = 0

    def next_action(
        self, screen: ScreenState, graph: ScreenGraphView, rng: random.Random, budget: BudgetView
    ) -> Action:
        if screen.window_name != ".Main":
            return Action(action_id="", type=ActionType.BACK, origin="explorer")
        index, self.turn = self.turn, self.turn + 1
        target = screen.elements[0 if index == 2 else 1 + index % 8].locator
        return Action(action_id="", type=ActionType.TAP, target=target, origin="explorer")


@pytest.mark.parametrize(
    ("leaks", "limit", "expected"),
    [(True, MAX_PROBES, True), (True, 0, False), (False, MAX_PROBES, False)],
    ids=["sizinti", "dogrulama-kapali", "gecici-tutma"],
)
def test_leak_opened_once_is_confirmed_and_a_temporary_hold_is_not(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, leaks: bool, limit: int, expected: bool
) -> None:
    monkeypatch.setattr(leak_probe, "MAX_PROBES", limit)
    others = [{"id": f"b{i}", "type": "button", "text": f"Ekran {i}", "goto": f"s{i}"} for i in range(8)]
    model = FakeAppModel.model_validate(
        {
            "app_id": "com.aegis.fake.leak",
            "start": "home",
            "screens": {
                "home": {
                    "window": ".Main",
                    "elements": [{"id": "leak", "type": "button", "text": "Aç", "goto": "leaky"}, *others],
                },
                "leaky": {"window": ".Leaky", "elements": [{"id": "t", "type": "text", "text": "x"}]},
                **{
                    f"s{i}": {"window": f".S{i}", "elements": [{"id": f"t{i}", "type": "text", "text": "y"}]}
                    for i in range(8)
                },
            },
        }
    )
    cfg = RunConfig.model_validate(
        {
            "run": {
                "duration_s": 25,
                "settle_ms": 100,
                "phases": ["explore"],
                "phase_ratios": {"explore": 1.0, "fuzz": 0.0, "stress": 0.0, "net_chaos": 0.0},
            },
            "telemetry": {"sample_every_n_actions": 2},
        }
    )
    driver = _LeakyDriver(model, FakeClock())
    driver.leaks = leaks
    _, events, _ = run_fake(
        tmp_path,
        model,
        cfg=cfg,
        driver=driver,
        strategy=_OpensLeakOnce(),
        oracles=[MemoryTrendOracle()],
        severity=SeverityRules({"PERF-MEM-*": Severity.MEDIUM}),
    )
    probes: list[dict[str, Any]] = [
        e.data for e in events if e.kind == "technical" and e.data.get("name") == "leak_probe"
    ]
    assert driver.closed == (3 if limit else 1)
    assert [p["window"] for p in probes][:1] == ([".Leaky"] if limit else [])
    found = [e for e in events if e.kind == "finding" and ACTIVITY_LEAK in str(e.data)]
    assert bool(found) is expected


class _HoldsTwo(FakeDriver):
    """Sızıntılı ekran kapanınca iki ekran tutulur; `leaks=False` ise 5 sn sonra bırakılır (zamanlayıcı)."""

    leaks = True
    closed_at: float | None = None
    _was = ""

    def get_screen(self) -> ScreenState:
        screen = super().get_screen()
        if self._was == ".Leaky" and screen.window_name == ".Main":
            self.closed_at = self.clock.now()
        self._was = screen.window_name
        return screen

    def collect_telemetry(self) -> TelemetrySnapshot:
        self.get_screen()
        snapshot = super().collect_telemetry()
        fresh = self.closed_at is not None and (self.leaks or self.clock.now() - self.closed_at < 5)
        extra = {"activities": (2.0 if fresh else 0.0) + 1.0, "activity_records": 1.0, "gc_forced": 1.0}
        return snapshot.model_copy(update={"metrics": extra})


class _OpensLeakSecond(ExplorationStrategy):
    name = "opens_leak_second"
    turn = 0

    def next_action(
        self, screen: ScreenState, graph: ScreenGraphView, rng: random.Random, budget: BudgetView
    ) -> Action:
        if screen.window_name != ".Main":
            return Action(action_id="", type=ActionType.BACK, origin="explorer")
        self.turn += 1
        return Action(
            action_id="",
            type=ActionType.TAP,
            target=screen.elements[0 if self.turn == 2 else 1].locator,
            origin="explorer",
        )


@pytest.mark.parametrize("leaks", [True, False], ids=["sizinti", "zamanlayici"])
def test_leak_is_proven_before_the_next_action(tmp_path: Path, leaks: bool) -> None:
    model = FakeAppModel.model_validate(
        {
            "app_id": "com.aegis.fake.leak",
            "start": "home",
            "screens": {
                "home": {
                    "window": ".Main",
                    "elements": [
                        {"id": "leak", "type": "button", "text": "Aç", "goto": "leaky"},
                        {"id": "other", "type": "button", "text": "Diğer", "goto": "other"},
                    ],
                },
                "leaky": {"window": ".Leaky", "elements": [{"id": "t", "type": "text", "text": "x"}]},
                "other": {"window": ".Other", "elements": [{"id": "u", "type": "text", "text": "y"}]},
            },
        }
    )
    cfg = RunConfig.model_validate(
        {
            "run": {
                "duration_s": 60,
                "settle_ms": 100,
                "phases": ["explore"],
                "phase_ratios": {"explore": 1.0, "fuzz": 0.0, "stress": 0.0, "net_chaos": 0.0},
            },
            "telemetry": {"sample_every_n_actions": 1},
        }
    )
    driver = _HoldsTwo(model, FakeClock())
    driver.leaks = leaks
    _, events, _ = run_fake(tmp_path, model, cfg=cfg, driver=driver, strategy=_OpensLeakSecond(), oracles=[])
    samples = [
        (i, e.data["snapshot"]["metrics"]["activities"], e.data["snapshot"]["timestamp"])
        for i, e in enumerate(events)
        if e.kind == "telemetry"
    ]
    first = next(n for n, (_, held, _) in enumerate(samples) if held == 3.0)
    start, second, third = samples[first : first + 3]
    between = [e.kind for e in events[start[0] : third[0]]]
    assert "action_planned" not in between  # hiçbir dokunuş süreci öldürme fırsatı bulmaz
    assert second[1] == 3.0
    assert third[2] - second[2] >= PROOF_SPAN_S
    assert third[1] == (3.0 if leaks else 1.0)
