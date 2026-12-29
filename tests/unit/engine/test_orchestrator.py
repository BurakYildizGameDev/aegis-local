from __future__ import annotations

import itertools
import random
from pathlib import Path
from typing import Any

import pytest

from aegis.core.clock import FakeClock
from aegis.core.errors import DriverTimeout, NotLaunchable
from aegis.core.events import RunEvent
from aegis.core.findings import Confidence, FindingCandidate, FindingCategory
from aegis.core.models import (
    Action,
    ActionResult,
    ActionType,
    Capability,
    DeviceEvent,
    DeviceEventType,
    PreflightCheck,
    PreflightReport,
    ResetLevel,
    ScreenState,
)
from aegis.drivers.fake.app_model import FakeAppModel
from aegis.drivers.fake.driver import FakeDriver
from aegis.engine.orchestrator import COOL_DOWN_MAX_S, LAST_EVENTS_WAIT_S
from aegis.engine.recovery import RecoveryLadder
from aegis.engine.strategies.base import BudgetView, ExplorationStrategy, ScreenGraphView
from aegis.engine.strategies.unvisited_first import UnvisitedFirst
from aegis.oracles.base import Oracle, OracleContext

from .helpers import config, run_fake

ALWAYS_CRASH: dict[str, Any] = {
    "app_id": "com.t",
    "start": "home",
    "screens": {"home": {"elements": [{"id": "boom", "type": "button"}]}},
    "bugs": [
        {
            "when": {"screen": "home", "tap": "boom"},
            "then": "crash_managed",
            "exception": "java.lang.NullPointerException",
        }
    ],
}
CALM: dict[str, Any] = {
    "app_id": "com.t",
    "start": "home",
    "screens": {
        "home": {"elements": [{"id": "go", "type": "button", "goto": "two"}]},
        "two": {"elements": [{"id": "x", "type": "button"}]},
    },
}


class TapFirst(ExplorationStrategy):
    name = "tap_first"

    def next_action(
        self, screen: ScreenState, graph: ScreenGraphView, rng: random.Random, budget: BudgetView
    ) -> Action | None:
        return Action(action_id="", type=ActionType.TAP, target=screen.elements[0].locator, origin="explorer")


def kinds(events: list[Any]) -> list[str]:
    return [e.kind for e in events]


def test_repeated_crash_is_one_finding_with_occurrences(tmp_path: Path) -> None:
    cfg = config(max_recoveries=100)
    result, events, _ = run_fake(tmp_path, ALWAYS_CRASH, strategy=TapFirst(), cfg=cfg)
    crashes = [e for e in events if e.kind == "device_event" and e.data["event"]["type"] == "crash_managed"]
    assert len(crashes) >= 10
    assert len(result.findings) == 1
    finding = result.findings[0]
    assert finding.rule_id == "STAB-CRASH-001"
    assert finding.occurrences == len(crashes)
    assert finding.repro is not None
    assert finding.repro.action_ids == ("A000001",)  # son başlatmadan beri tek aksiyon
    recoveries = [e.data for e in events if e.kind == "recovery" and e.data["reason"] == "app_died"]
    assert len(recoveries) >= len(crashes)
    assert all(r["step"] == "launch" for r in recoveries)


def test_exactly_ten_crashes_counts_ten(tmp_path: Path) -> None:
    # 10 kez tekrarlanan çökme → 1 bulgu, occurrences=10 (yol haritası A2 kabul kriteri)
    class TenTaps(TapFirst):
        def __init__(self) -> None:
            self.calls = 0
            self.orch: Any = None

        def next_action(
            self, screen: ScreenState, graph: ScreenGraphView, rng: random.Random, budget: BudgetView
        ) -> Action | None:
            self.calls += 1
            if self.calls == 10:
                self.orch.request_stop()  # 10. dokunuş yapılır, sonra döngü durur
            return super().next_action(screen, graph, rng, budget)

    strategy = TenTaps()
    result, events, _ = run_fake(
        tmp_path,
        ALWAYS_CRASH,
        strategy=strategy,
        cfg=config(duration_s=600, max_recoveries=100),
        on_orchestrator=lambda o: setattr(strategy, "orch", o),
    )
    assert result.reason == "interrupted"
    assert sum(1 for e in events if e.kind == "device_event") == 10
    assert len(result.findings) == 1
    assert result.findings[0].occurrences == 10


def _recovery_gaps(events: list[RunEvent]) -> list[float]:
    at = [e.ts for e in events if e.kind == "phase_changed" and e.data["to"] == "recover"]
    return [b - a for a, b in itertools.pairwise(at)]


def test_hopeless_recoveries_wait_longer_and_longer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Donan cihaz 15 kurtarmayı 10 saniyede tüketiyordu: aralar açılmalı ama sınırlı kalmalı."""

    def frozen(*_args: object, **_detail: object) -> None:
        raise DriverTimeout("sistem yanıt vermiyor")

    monkeypatch.setattr(RecoveryLadder, "recover", frozen)
    _, events, _ = run_fake(tmp_path, ALWAYS_CRASH, strategy=TapFirst(), cfg=config(max_recoveries=14))
    gaps = _recovery_gaps(events)
    assert gaps[-1] - gaps[0] == pytest.approx(COOL_DOWN_MAX_S, abs=1.0)
    assert gaps == sorted(gaps)


def test_hung_device_ends_the_run_as_unfinished(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Koşu 52392965057: Android kilitlendi, 9 kurtarmanın her biri 60 sn'de düştü, süre 15 sınırından
    önce doldu ve koşu normal bitmiş göründü."""

    def hung(ladder: RecoveryLadder, *_args: object, **_detail: object) -> None:
        ladder.host._o.ctx.clock.sleep(60)  # type: ignore[attr-defined]
        raise DriverTimeout("am start 60 sn'de dönmedi")

    monkeypatch.setattr(RecoveryLadder, "recover", hung)
    result, events, _ = run_fake(tmp_path, ALWAYS_CRASH, strategy=TapFirst(), cfg=config(duration_s=3600))
    assert result.reason == "driver_unresponsive"
    assert sum(e.kind == "recovery" for e in events) == 4


def test_app_that_comes_back_and_crashes_again_is_not_waited_for(tmp_path: Path) -> None:
    _, events, _ = run_fake(tmp_path, ALWAYS_CRASH, strategy=TapFirst(), cfg=config(max_recoveries=12))
    gaps = _recovery_gaps(events)
    assert gaps
    assert max(gaps) < COOL_DOWN_MAX_S


class StubbornLaunch(FakeDriver):
    """İlk açılıştan sonra süreç ölür; LAUNCH yalnızca eski görevi öne getirir, yeniden başlatma işe yarar."""

    starts = 0

    def launch(self) -> None:
        self.starts += 1
        super().launch()
        if self.starts > 1:
            self._kill()

    def reset_app_state(self, level: ResetLevel) -> None:
        self.starts = 0
        super().reset_app_state(level)


def test_app_that_launch_cannot_bring_back_is_restarted(tmp_path: Path) -> None:
    """Kör tur (Cairn): 15 kurtarmanın hepsi aynı etkisiz LAUNCH'tı ve koşu 2. dakikada bitti."""
    driver = StubbornLaunch(FakeAppModel.model_validate(ALWAYS_CRASH), FakeClock())
    result, events, _ = run_fake(
        tmp_path, ALWAYS_CRASH, strategy=TapFirst(), cfg=config(max_recoveries=14), driver=driver
    )
    steps = [e.data["step"] for e in events if e.kind == "recovery" and e.data["reason"] == "app_died"]
    assert steps[:4] == ["launch", "launch", "launch", "restart"]
    assert result.reason != "max_recoveries" or steps.count("restart") > 1


def test_max_recoveries_stops_run(tmp_path: Path) -> None:
    result, events, _ = run_fake(tmp_path, ALWAYS_CRASH, strategy=TapFirst(), cfg=config(max_recoveries=3))
    assert result.reason == "max_recoveries"
    assert events[-1].kind == "run_finished"
    assert events[-1].data["reason"] == "max_recoveries"
    assert [e.data["step"] for e in events if e.kind == "recovery"][-1] == "give_up"


def test_action_that_hangs_the_screen_read_counts_as_tried(tmp_path: Path) -> None:
    """(W10) Basınca donan düğmeden sonra ekran okunamıyor; aksiyon denenmiş sayılmadığı için her yeniden
    başlatmada yine o seçiliyordu (kabul koşusunda 603 sn'nin 406 sn'si tek düğmeye gitti)."""
    app = {
        "app_id": "com.t",
        "start": "home",
        "screens": {"home": {"elements": [{"id": n, "type": "button"} for n in ("heavy", "a", "b", "c")]}},
    }

    class HangingDriver(FakeDriver):
        hung = False

        def reconnect(self) -> bool:
            return True

        def perform(self, action: Action) -> ActionResult:
            result = super().perform(action)
            self.hung = action.target is not None and "heavy" in (action.target.resource_id or "")
            return result

        def get_screen(self) -> ScreenState:
            if self.hung:
                self.hung = False
                self.clock.sleep(3.0)
                raise DriverTimeout("UIA çağrısı zaman aşımına uğradı")
            return super().get_screen()

    for seed in range(1, 7):
        driver = HangingDriver(FakeAppModel.model_validate(app), FakeClock())
        _, events, _ = run_fake(
            tmp_path,
            app,
            driver=driver,
            strategy=UnvisitedFirst(driver.capabilities()),
            seed=seed,
            cfg=config(duration_s=60),
            name=f"events-{seed}.jsonl",
        )
        taps = [
            e.data["action"]["target"]["resource_id"].rsplit("/", 1)[-1]
            for e in events
            if e.kind == "action_planned" and e.data["action"]["type"] == "tap"
        ]
        # Her düğme bir kez denenmeden hiçbiri yinelenmez.
        assert sorted(taps[:4]) == ["a", "b", "c", "heavy"], (seed, taps[:8])


def test_event_order_and_phases(tmp_path: Path) -> None:
    result, events, orch = run_fake(tmp_path, CALM)
    assert result.reason == "budget_exhausted"
    assert events[0].kind == "run_started"
    assert events[-1].kind == "run_finished"
    transitions = [(e.data["from"], e.data["to"]) for e in events if e.kind == "phase_changed"]
    assert transitions[:4] == [
        ("init", "preflight"),
        ("preflight", "setup"),
        ("setup", "launch"),
        ("launch", "explore"),
    ]
    assert ("explore", "fuzz") in transitions
    assert ("fuzz", "stress") in transitions
    assert transitions[-1] == ("stress", "teardown")
    assert events[-1].ts >= 30
    served = getattr(orch.driver, "served_driver", orch.driver)  # AEGIS_TEST_RPC=1: ajandaki sürücü
    assert served.torn_down
    planned = [e.data["action"]["action_id"] for e in events if e.kind == "action_planned"]
    assert planned == [f"A{i:06d}" for i in range(1, len(planned) + 1)]
    assert result.actions == len(planned)
    assert any(e.kind == "telemetry" for e in events)
    observed = [e.data["screen_hash"] for e in events if e.kind == "screen_observed"]
    assert all(a != b for a, b in itertools.pairwise(observed))  # yalnızca değişimde yazılır


def test_same_seed_same_events_different_seed_differs(tmp_path: Path) -> None:
    _, a, _ = run_fake(tmp_path, CALM, seed=5, name="a.jsonl")
    _, b, _ = run_fake(tmp_path, CALM, seed=5, name="b.jsonl")
    _, _c, _ = run_fake(tmp_path, CALM, seed=6, name="c.jsonl")
    assert (tmp_path / "a.jsonl").read_bytes() == (tmp_path / "b.jsonl").read_bytes()
    assert (tmp_path / "a.jsonl").read_bytes() != (tmp_path / "c.jsonl").read_bytes()
    assert a == b


def test_left_app_is_brought_to_foreground(tmp_path: Path) -> None:
    class AlwaysBack(ExplorationStrategy):
        name = "back"

        def next_action(
            self, screen: ScreenState, graph: ScreenGraphView, rng: random.Random, budget: BudgetView
        ) -> Action | None:
            return Action(action_id="", type=ActionType.BACK, origin="explorer")

    result, events, _ = run_fake(
        tmp_path, CALM, strategy=AlwaysBack(), cfg=config(duration_s=5, phases=["explore"])
    )
    steps = [e.data["step"] for e in events if e.kind == "recovery"]
    assert steps
    assert set(steps) == {"foreground"}
    origins = {e.data["action"]["origin"] for e in events if e.kind == "action_planned"}
    assert origins == {"explorer", "recovery"}
    acts = [e.data["action"] for e in events if e.kind == "action_planned"]
    recovery = [a["type"] for a in acts if a["origin"] == "recovery"]
    assert recovery[:4] == ["back", "back", "foreground", "foreground"]  # ana ekranda BACK bir kez denenir
    assert result.reason == "budget_exhausted"  # başarılı aksiyonlar ardışık sayacı sıfırlar


def test_none_action_falls_back_to_back_and_screen_cap(tmp_path: Path) -> None:
    class Nothing(ExplorationStrategy):
        name = "nothing"

        def next_action(
            self, screen: ScreenState, graph: ScreenGraphView, rng: random.Random, budget: BudgetView
        ) -> Action | None:
            return None

    _, events, _ = run_fake(tmp_path, CALM, strategy=Nothing(), cfg=config(duration_s=3))
    assert {e.data["action"]["type"] for e in events if e.kind == "action_planned"} <= {"back", "foreground"}
    capped = config(duration_s=10).model_copy(
        update={"explore": config().explore.model_copy(update={"max_actions_per_screen": 1})}
    )
    _, events, _ = run_fake(tmp_path, CALM, strategy=TapFirst(), cfg=capped, name="cap.jsonl")
    types = [e.data["action"]["type"] for e in events if e.kind == "action_planned"]
    assert "back" in types


def test_stop_request_interrupts_and_reports(tmp_path: Path) -> None:
    reports: list[int] = []
    result_holder: dict[str, Any] = {}

    class StopAfter(TapFirst):
        calls = 0

        def next_action(
            self, screen: ScreenState, graph: ScreenGraphView, rng: random.Random, budget: BudgetView
        ) -> Action | None:
            StopAfter.calls += 1
            if StopAfter.calls == 3:
                result_holder["orch"].request_stop()
            return super().next_action(screen, graph, rng, budget)

    model = FakeAppModel.model_validate(CALM)
    clock = FakeClock()
    driver = FakeDriver(model, clock)

    from aegis.core.events import EventWriter
    from aegis.core.models import Platform, TargetSpec
    from aegis.core.seeds import RunContext
    from aegis.engine.orchestrator import Orchestrator
    from aegis.oracles.crash import CrashOracle

    from .helpers import RULES

    with EventWriter(tmp_path / "e.jsonl", clock) as writer:
        orch = Orchestrator(
            driver,
            [CrashOracle()],
            StopAfter(),
            RunContext(1, clock),
            writer,
            config(),
            RULES,
            TargetSpec(artifact_path=Path("m"), platform=Platform.FAKE),
            report_hook=lambda: reports.append(1),
        )
        result_holder["orch"] = orch
        result = orch.run()
    assert result.reason == "interrupted"
    assert result.actions == 3
    assert reports == [1]
    assert result.report_written
    assert driver.torn_down


def test_second_stop_skips_report(tmp_path: Path) -> None:
    reports: list[int] = []

    class StopTwice(TapFirst):
        def __init__(self) -> None:
            self.orch: Any = None

        def next_action(
            self, screen: ScreenState, graph: ScreenGraphView, rng: random.Random, budget: BudgetView
        ) -> Action | None:
            self.orch.request_stop()
            self.orch.request_stop()
            return super().next_action(screen, graph, rng, budget)

    strategy = StopTwice()
    model = FakeAppModel.model_validate(CALM)

    class Hooked(FakeDriver):
        pass

    clock = FakeClock()
    from aegis.core.events import EventWriter
    from aegis.core.models import Platform, TargetSpec
    from aegis.core.seeds import RunContext
    from aegis.engine.orchestrator import Orchestrator

    from .helpers import RULES

    with EventWriter(tmp_path / "e.jsonl", clock) as writer:
        orch = Orchestrator(
            Hooked(model, clock),
            [],
            strategy,
            RunContext(1, clock),
            writer,
            config(),
            RULES,
            TargetSpec(artifact_path=Path("m"), platform=Platform.FAKE),
            report_hook=lambda: reports.append(1),
        )
        strategy.orch = orch
        result = orch.run()
    assert reports == []
    assert not result.report_written


def test_preflight_blocked(tmp_path: Path) -> None:
    class Blocked(FakeDriver):
        def preflight(self) -> PreflightReport:
            return PreflightReport(
                checks=(PreflightCheck(name="device", ok=False, severity="blocker", detail="yok"),)
            )

    model = FakeAppModel.model_validate(CALM)
    result, events, _ = run_fake(tmp_path, model, driver=Blocked(model, FakeClock()))
    assert result.preflight_blocked
    assert result.actions == 0
    transitions = [e.data["to"] for e in events if e.kind == "phase_changed"]
    assert transitions == ["preflight", "aborted", "teardown"]


def test_engine_error_still_tears_down(tmp_path: Path) -> None:
    class Broken(FakeDriver):
        def get_screen(self) -> ScreenState:
            raise RuntimeError("ağaç okunamadı")

    model = FakeAppModel.model_validate(CALM)
    driver = Broken(model, FakeClock())
    result, events, _ = run_fake(tmp_path, model, driver=driver)
    assert result.reason == "error"
    assert result.error == "RuntimeError: ağaç okunamadı"
    assert driver.torn_down
    assert events[-1].kind == "run_finished"
    assert any(e.kind == "technical" and e.data["name"] == "engine_error" for e in events)


def test_app_without_launcher_finishes_without_tool_error(tmp_path: Path) -> None:
    """A17 körlemesine tur: başlatıcısız uygulama keşfedilemez; koşu araç hatası olmadan, nedeni ve
    sınırlaması yazılarak biter (statik analiz yine yapılmıştır)."""

    class NoLauncher(FakeDriver):
        def launch(self) -> None:
            raise NotLaunchable("başlatıcı etkinliği yok")

    model = FakeAppModel.model_validate(CALM)
    driver = NoLauncher(model, FakeClock())
    result, events, _ = run_fake(tmp_path, model, driver=driver)
    assert result.reason == "not_launchable"
    assert result.error is None
    assert result.actions == 0
    assert driver.torn_down
    assert not any(e.kind == "technical" and e.data["name"] == "engine_error" for e in events)
    assert any(e.kind == "technical" and e.data["name"] == "not_launchable" for e in events)
    assert events[-1].kind == "run_finished"


def test_teardown_failure_is_recorded(tmp_path: Path) -> None:
    class BadTeardown(FakeDriver):
        def teardown(self) -> None:
            raise OSError("cihaz koptu")

    model = FakeAppModel.model_validate(CALM)
    result, events, _ = run_fake(
        tmp_path, model, driver=BadTeardown(model, FakeClock()), cfg=config(duration_s=2)
    )
    assert result.reason == "budget_exhausted"
    assert any(e.kind == "technical" and e.data["name"] == "teardown_failed" for e in events)
    assert events[-1].kind == "run_finished"


def test_oracle_disabled_without_capability(tmp_path: Path) -> None:
    class NoCrashEvents(FakeDriver):
        def capabilities(self) -> frozenset[Capability]:
            return super().capabilities() - {Capability.CRASH_EVENTS}

    model = FakeAppModel.model_validate(ALWAYS_CRASH)
    result, events, _ = run_fake(
        tmp_path,
        model,
        driver=NoCrashEvents(model, FakeClock()),
        strategy=TapFirst(),
        cfg=config(duration_s=5, max_recoveries=100),
    )
    assert result.findings == ()
    assert any(e.kind == "technical" and e.data.get("oracles") == ["CrashOracle"] for e in events)


def test_crash_on_launch_is_stab_crash_003(tmp_path: Path) -> None:
    model = {
        "app_id": "com.t",
        "start": "home",
        "screens": {"home": {"elements": [{"id": "x", "type": "button"}]}},
        "bugs": [{"when": {"screen": "home", "launch": True}, "then": "crash_managed"}],
    }
    result, events, _ = run_fake(tmp_path, model, cfg=config(duration_s=5, max_recoveries=6))
    # A6: 3 başlatma çökmesi → çökme döngüsü (ayrı bulgu) → CLEAR_DATA → SNAPSHOT → koşu biter
    assert [f.rule_id for f in result.findings] == ["STAB-CRASH-003", "STAB-CRASH-003"]
    assert sum(1 for f in result.findings if "Çökme döngüsü" in f.title) == 1
    assert result.reason == "crash_loop"
    steps = [e.data["step"] for e in events if e.kind == "recovery"]
    assert steps[-4:] == ["crash_loop_detected", "clear_data", "snapshot", "give_up"]


@pytest.mark.parametrize("reason", ["budget_exhausted"])
def test_oracle_context_views(tmp_path: Path, reason: str) -> None:
    result, _events, orch = run_fake(tmp_path, CALM, cfg=config(duration_s=3))
    ctx = orch._oracle_ctx
    assert ctx.app_id == "com.t"
    assert ctx.config is orch.config
    assert ctx.clock is orch.ctx.clock
    assert len(ctx.recent_actions(2)) == 2
    assert ctx.recent_actions(0) == []
    assert all(e.kind == "telemetry" for e in ctx.recent_events({"telemetry"}, 100))
    assert ctx.canary_registry().find("AGC-1") == []
    assert ctx.canary_registry().info("AGC-1") is None
    assert result.reason == reason


# ---------------------------------------------------------------- A5: olay zamanı, bildirimler
JAVA_RAW = "FATAL EXCEPTION: main\njava.lang.IllegalStateException: x\n\tat com.t.A.b(A.kt:1)\n"


def test_late_crash_drained_before_relaunch_is_not_launch_crash(tmp_path: Path) -> None:
    """Çökme bloğu bir sonraki drain'de gelir: yeniden başlatmadan önce boşaltılır → STAB-CRASH-001."""

    class LateCrash(FakeDriver):
        def __init__(self, model: FakeAppModel) -> None:
            super().__init__(model, FakeClock())
            self.late: list[DeviceEvent] = []
            self.hold = 0
            self.crashed = False

        def perform(self, action: Action) -> ActionResult:
            result = super().perform(action)
            if not self.crashed:
                self.crashed = True
                self._kill()
                self.late = [
                    DeviceEvent(
                        type=DeviceEventType.CRASH_MANAGED,
                        timestamp=self.clock.now(),
                        pid=1,
                        summary="x",
                        raw=JAVA_RAW,
                    )
                ]
                self.hold = 1
            return result

        def drain_events(self) -> list[DeviceEvent]:
            out = super().drain_events()
            if self.late:
                if self.hold:
                    self.hold -= 1
                else:
                    out, self.late = out + self.late, []
            return out

    model = FakeAppModel.model_validate(CALM)
    result, events, _ = run_fake(
        tmp_path, model, driver=LateCrash(model), strategy=TapFirst(), cfg=config(duration_s=3)
    )
    assert [f.rule_id for f in result.findings] == ["STAB-CRASH-001"]
    crash = next(e for e in events if e.kind == "device_event")
    assert "context" not in crash.data


def test_crash_of_the_last_action_is_not_missed(tmp_path: Path) -> None:
    """Son eylemin çökmesi loga koşu biterken düşer (API 30, tur 52019480934)."""

    class CrashAtTheEnd(FakeDriver):
        performed = 0.0
        sent = False

        def perform(self, action: Action) -> ActionResult:
            result = super().perform(action)
            self.performed = self.clock.now()
            return result

        def drain_events(self) -> list[DeviceEvent]:
            out = super().drain_events()
            if self.performed and not self.sent and self.clock.now() - self.performed >= LAST_EVENTS_WAIT_S:
                self.sent = True
                crash = DeviceEventType.CRASH_MANAGED
                out.append(
                    DeviceEvent(type=crash, timestamp=self.performed, pid=1, summary="x", raw=JAVA_RAW)
                )
            return out

    model = FakeAppModel.model_validate(CALM)
    result, _, _ = run_fake(
        tmp_path,
        model,
        driver=CrashAtTheEnd(model, FakeClock()),
        strategy=TapFirst(),
        cfg=config(duration_s=3),
    )
    assert [f.rule_id for f in result.findings] == ["STAB-CRASH-001"]


def test_driver_notices_become_technical_events(tmp_path: Path) -> None:
    class Noisy(FakeDriver):
        sent = False

        def drain_notices(self) -> list[dict[str, Any]]:
            if self.sent:
                return []
            self.sent = True
            return [{"name": "log_stream_restarted", "stream": "crash", "attempt": 1}]

    model = FakeAppModel.model_validate(CALM)
    _, events, _ = run_fake(tmp_path, model, driver=Noisy(model, FakeClock()), cfg=config(duration_s=2))
    [notice] = [e for e in events if e.kind == "technical" and e.data["name"] == "log_stream_restarted"]
    assert notice.data == {
        "name": "log_stream_restarted",
        "stream": "crash",
        "attempt": 1,
        "source": "driver",
    }


def test_correlation_anchor_uses_device_event_time(tmp_path: Path) -> None:
    _, _, orch = run_fake(tmp_path, CALM, cfg=config(duration_s=2))
    now = orch.ctx.clock.now()

    def device(stamp: Any) -> RunEvent:
        return RunEvent(seq=1, ts=now, kind="device_event", data={"event": {"timestamp": stamp}})

    assert orch._anchor(device(now - 3.0)) == now - 3.0
    assert orch._anchor(device(now + 50.0)) == now  # gelecek kabul edilmez
    assert orch._anchor(device(None)) == now
    assert orch._anchor(RunEvent(seq=2, ts=now, kind="telemetry", data={})) == now


def test_action_log_uses_start_time_and_anr_lookback(tmp_path: Path) -> None:
    """Donmuş uygulamada eylem uzun sürer: korelasyon eylemin BAŞLANGICINA göre; ANR penceresi geniş."""
    holder: dict[str, Any] = {}

    class SlowTap(FakeDriver):
        def perform(self, action: Action) -> ActionResult:
            result = super().perform(action)
            holder["orch"].ctx.clock.advance(20.0)
            return result

    model = FakeAppModel.model_validate(CALM)
    _, events, orch = run_fake(
        tmp_path,
        model,
        driver=SlowTap(model, FakeClock()),
        strategy=TapFirst(),
        cfg=config(duration_s=60),
        on_orchestrator=lambda o: holder.update(orch=o),
    )
    performed = [e.ts for e in events if e.kind == "action_performed"]
    logged = [t for t, _ in orch.action_log]
    assert logged
    assert all(done - start >= 20.0 for start, done in zip(logged, performed, strict=False))

    def device(type_: str) -> RunEvent:
        return RunEvent(seq=1, ts=0.0, kind="device_event", data={"event": {"type": type_}})

    assert orch._lookback(device("anr")) == 10.0
    assert orch._lookback(device("crash_managed")) == 0.0
    assert orch._lookback(RunEvent(seq=1, ts=0.0, kind="telemetry", data={})) == 0.0


class EndOfRunOracle(Oracle):
    """Yalnızca koşu sonunda karar veren oracle (bellek sızıntısı gibi, ADR 0039)."""

    rule_ids = ("STAB-CRASH-END",)

    def on_event(self, ctx: OracleContext, event: RunEvent) -> list[FindingCandidate]:
        return []

    def finalize(self, ctx: OracleContext) -> list[FindingCandidate]:
        return [
            FindingCandidate(
                rule_id="STAB-CRASH-END",
                title="sonda",
                category=FindingCategory.PERFORMANCE,
                confidence=Confidence.LIKELY,
                fingerprint_key="end",
                description="koşu sonunda",
                related_seqs=(),
            )
        ]


class BrokenFinalize(EndOfRunOracle):
    def finalize(self, ctx: OracleContext) -> list[FindingCandidate]:
        raise RuntimeError("bozuk")


def test_oracle_finalize_runs_at_teardown(tmp_path: Path) -> None:
    _, events, orch = run_fake(tmp_path, CALM, oracles=[BrokenFinalize(), EndOfRunOracle()])
    [finding] = orch.findings.findings
    assert finding.rule_id == "STAB-CRASH-END"
    teardown = next(e for e in events if e.kind == "phase_changed" and e.data["to"] == "teardown")
    assert finding.first_seen_seq == teardown.seq
    [failed] = [e for e in events if e.kind == "technical" and e.data["name"] == "oracle_finalize_failed"]
    assert failed.data["oracle"] == "BrokenFinalize"


class _SlowDrawing(FakeDriver):
    """Uygulama açıldıktan sonra `blank` okuma boyunca öğesiz görünür."""

    blank = 0
    blank_actions = 0
    reads = 0
    empty = False

    def get_screen(self) -> ScreenState:
        self.reads += 1
        screen = super().get_screen()
        self.empty = screen.is_target_app and self.blank > 0
        if not self.empty:
            return screen
        self.blank -= 1
        return screen.model_copy(update={"elements": ()})

    def perform(self, action: Action) -> ActionResult:
        self.blank_actions += self.empty
        return super().perform(action)


@pytest.mark.parametrize(("blank", "acts"), [(4, False), (10_000, True)])
def test_no_action_is_taken_before_the_app_has_drawn(tmp_path: Path, blank: int, acts: bool) -> None:
    driver = _SlowDrawing(FakeAppModel.model_validate(CALM), FakeClock())
    driver.blank = blank
    _, events, _ = run_fake(tmp_path, CALM, driver=driver)
    actions = sum(e.kind == "action_performed" for e in events)
    assert actions > 5
    assert (driver.blank_actions > 0) is acts  # gerçekten boş pencerede koşu sürer
    assert driver.reads < 3 * actions + 30  # ve her eylemde yeniden beklenmez
