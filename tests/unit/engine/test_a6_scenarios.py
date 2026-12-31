"""A6 sahte (fake) senaryoları: keşif, setup flow'lar, kurtarma merdiveni (TDD-1 §7, §11).

Yol haritası A6 testleri: "bir ekranda takılma", "çökme döngüsü", "uygulama dışına çıkma" ve
"login arkasındaki gizli çökme setup flow ile bulunuyor, flow olmadan bulunmuyor".
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from aegis.core.config import RunConfig
from aegis.core.errors import DriverTimeout
from aegis.core.events import RunEvent
from aegis.core.findings import Severity
from aegis.core.models import Action, ActionResult, ActionType, Capability, ScreenState
from aegis.core.severity import SeverityRules
from aegis.drivers.fake.app_model import load_app_model
from aegis.drivers.fake.driver import FakeDriver
from aegis.engine.strategies.random_walk import RandomWalk
from aegis.engine.strategies.unvisited_first import UnvisitedFirst
from aegis.oracles.crash import CrashOracle
from aegis.oracles.error_dialog import ErrorDialogOracle
from aegis.oracles.ui_stuck import UiStuckOracle

from . import helpers
from .helpers import run_fake

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "fake_apps"
GATE = load_app_model(FIXTURES / "login_gate.yaml")
TRAPS = load_app_model(FIXTURES / "traps.yaml")
DEEP = load_app_model(FIXTURES / "deep.yaml")
CAPS = frozenset(Capability) - {Capability.NETWORK_PROXY, Capability.HANDLE_METRICS}
helpers.RULES = SeverityRules({"STAB-CRASH-*": Severity.HIGH, "UX-*": Severity.LOW})

LOGIN_FLOW: dict[str, Any] = {
    "login": {
        "when": ["after_launch", "after_clear_data"],
        "only_if": {"element": {"resource_id": "password"}},
        "steps": [
            {"action": "input_text", "locator": {"resource_id": "email"}, "value": "a@b.c"},
            {
                "action": "input_text",
                "locator": {"resource_id": "password"},
                "value": "s3cret",
                "secret": True,
            },
            {"action": "tap", "locator": {"text": "Giriş"}},
            {"expect": {"window_name_contains": "Main", "timeout_s": 5}},
        ],
    }
}


def cfg(duration: int = 60, flows: dict[str, Any] | None = None, **explore: Any) -> RunConfig:
    return RunConfig.model_validate(
        {
            "run": {"duration_s": duration, "settle_ms": 100, "max_recoveries": 20},
            "explore": explore,
            "setup_flows": flows or {},
        }
    )


def tech(events: list[RunEvent], name: str) -> list[dict[str, Any]]:
    return [e.data for e in events if e.kind == "technical" and e.data.get("name") == name]


def recoveries(events: list[RunEvent]) -> list[dict[str, Any]]:
    return [e.data for e in events if e.kind == "recovery"]


# ---------------------------------------------------------------- setup flow'lar
def test_hidden_crash_behind_login_found_only_with_setup_flow(tmp_path: Path) -> None:
    """Gizli çökme tek koşuda yaklaşık yarı yarıya bulunuyor: tek tohum yerine dört tohuma bakılır."""
    hidden = "experimental sync without token"
    found: dict[bool, list[bool]] = {True: [], False: []}
    for seed in range(1, 5):
        for flow in (True, False):
            result, events, _ = run_fake(
                tmp_path,
                GATE,
                strategy=UnvisitedFirst(CAPS),
                cfg=cfg(120, LOGIN_FLOW if flow else None),
                seed=seed,
                name=f"{seed}-{flow}.jsonl",
            )
            found[flow].append(any(hidden in f.description for f in result.findings))
            assert bool(tech(events, "setup_flow_done")) is flow
    assert any(found[True])
    assert not any(found[False])


def test_secret_value_masked_in_events(tmp_path: Path) -> None:
    _, _, _ = run_fake(tmp_path, GATE, strategy=UnvisitedFirst(CAPS), cfg=cfg(20, LOGIN_FLOW))
    text = (tmp_path / "events.jsonl").read_text(encoding="utf-8")
    assert "s3cret" not in text
    assert "***REDACTED:" in text
    assert '"origin":"setup_flow"' in text


def test_only_if_skips_flow_when_session_exists_and_failure_is_reported(tmp_path: Path) -> None:
    driver = FakeDriver(GATE, helpers.FakeClock())
    driver._flags.add("logged_in")  # oturum hatırlanıyor: giriş ekranı gelmez
    _, events, _ = run_fake(
        tmp_path, GATE, driver=driver, strategy=UnvisitedFirst(CAPS), cfg=cfg(10, LOGIN_FLOW)
    )
    assert tech(events, "setup_flow_skipped")
    assert not tech(events, "setup_flow_done")

    broken = {"login": {"steps": [{"action": "tap", "locator": {"text": "Yok böyle düğme"}, "timeout_s": 1}]}}
    _, events, _ = run_fake(
        tmp_path, GATE, strategy=UnvisitedFirst(CAPS), cfg=cfg(10, broken), name="broken.jsonl"
    )
    [failed] = tech(events, "setup_flow_failed")
    assert failed["step"] == 0
    assert "öğe bulunamadı" in failed["error"]


@pytest.mark.parametrize(("blank_reads", "outcome"), [(3, "setup_flow_done"), (10**6, "setup_flow_skipped")])
def test_login_is_not_skipped_while_the_screen_is_still_blank(
    tmp_path: Path, blank_reads: int, outcome: str
) -> None:
    """GitHub'ın emülatöründe görüldü: giriş ekranı henüz çizilmemişken bakılınca giriş atlanıyordu."""

    class SlowDrawing(FakeDriver):
        reads = 0

        def get_screen(self) -> ScreenState:
            screen = super().get_screen()
            self.reads += 1
            return screen if self.reads > blank_reads else screen.model_copy(update={"elements": ()})

    driver = SlowDrawing(GATE, helpers.FakeClock())
    _, events, _ = run_fake(
        tmp_path, GATE, driver=driver, strategy=UnvisitedFirst(CAPS), cfg=cfg(10, LOGIN_FLOW)
    )
    assert tech(events, outcome)  # hiç çizilmeyen ekran koşuyu durdurmaz


@pytest.mark.parametrize(("slow_reads", "finished"), [(2, True), (1000, False)])
def test_setup_flow_survives_slow_first_reads(tmp_path: Path, slow_reads: int, finished: bool) -> None:
    """Yeni açılan uygulamanın ilk okumaları geç kalırsa giriş yine yapılır; hiç gelmezse koşu biter."""

    class SlowStart(FakeDriver):
        reads = 0

        def get_screen(self) -> ScreenState:
            self.reads += 1
            if self.reads <= slow_reads:
                raise DriverTimeout("UIA çağrısı zaman aşımına uğradı")
            return super().get_screen()

    driver = SlowStart(GATE, helpers.FakeClock())
    result, events, _ = run_fake(
        tmp_path, GATE, driver=driver, strategy=UnvisitedFirst(CAPS), cfg=cfg(10, LOGIN_FLOW)
    )
    assert bool(tech(events, "setup_flow_done")) is finished
    assert tech(events, "flow_screen_retry")
    assert (result.reason == "error") is not finished


def test_dangerous_logout_reruns_login_flow(tmp_path: Path) -> None:
    config = cfg(240, LOGIN_FLOW, dangerous_probability=0.5)
    _, events, _ = run_fake(tmp_path, GATE, strategy=UnvisitedFirst(CAPS, config.explore), cfg=config)
    dangerous = [
        e
        for e in events
        if e.kind == "action_planned" and e.data["action"].get("params", {}).get("dangerous")
    ]
    assert dangerous, "çıkış düğmesi düşük olasılıkla da olsa denenmeli"
    assert len(tech(events, "setup_flow_done")) >= 2  # ilk giriş + çıkış sonrası yeniden giriş


def test_avoid_patterns_never_tapped(tmp_path: Path) -> None:
    config = cfg(120, LOGIN_FLOW, avoid_patterns=["(?i)çıkış"], dangerous_probability=1.0)
    strategy = UnvisitedFirst(CAPS, config.explore)
    _, events, _ = run_fake(tmp_path, GATE, strategy=strategy, cfg=config)
    targets = [
        (e.data["action"].get("target") or {}).get("resource_id")
        for e in events
        if e.kind == "action_planned"
    ]
    assert "logout" not in targets


# ---------------------------------------------------------------- kurtarma merdiveni
def test_leaving_app_returns_within_three_actions(tmp_path: Path) -> None:
    _, events, _ = run_fake(tmp_path, GATE, strategy=UnvisitedFirst(CAPS), cfg=cfg(120, LOGIN_FLOW))
    left = [
        i
        for i, e in enumerate(events)
        if e.kind == "device_event" and e.data["event"]["type"] == "left_target_app"
    ]
    assert left
    for index in left:
        back_in = next(
            i
            for i, e in enumerate(events)
            if i > index and e.kind == "screen_observed" and e.data["is_target_app"]
        )
        actions = [e for e in events[index:back_in] if e.kind == "action_performed"]
        assert len(actions) <= 3
    assert {r["step"] for r in recoveries(events) if r["reason"] == "left_target_app"} <= {
        "back",
        "foreground",
    }


def test_stuck_screen_back_then_restart_and_ux_finding(tmp_path: Path) -> None:
    result, events, _ = run_fake(
        tmp_path,
        TRAPS,
        strategy=UnvisitedFirst(CAPS, cfg().explore),
        cfg=cfg(120, avoid_patterns=["(?i)bozuk|web"], stuck_after_actions=4),
        oracles=[CrashOracle(), UiStuckOracle()],
    )
    stuck = [r for r in recoveries(events) if r["reason"] == "ui_stuck"]
    assert [r["step"] for r in stuck][:2] == ["back", "restart"]
    assert stuck[0]["back_effective"] is False
    [finding] = [f for f in result.findings if f.rule_id == "UX-STUCK-001"]
    assert ".KioskActivity" in finding.title
    assert result.reason == "budget_exhausted"


def test_undelivered_actions_are_not_evidence_of_a_stuck_screen(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """(W9b, Joplin + Paint) Dokunuşlar başka pencere yüzünden gönderilmediyse kurtarma yine çalışır ama
    UX-STUCK-001 üretilmez."""
    perform = FakeDriver.perform

    def covered(self: FakeDriver, action: Action) -> ActionResult:
        if action.type is ActionType.TAP and self.get_screen().window_name.endswith("KioskActivity"):
            now = self.clock.now()
            return ActionResult(
                action_id=action.action_id,
                ok=False,
                error_code="OUTSIDE_TARGET",
                started_at=now,
                ended_at=now,
            )
        return perform(self, action)

    monkeypatch.setattr(FakeDriver, "perform", covered)
    result, events, _ = run_fake(
        tmp_path,
        TRAPS,
        strategy=UnvisitedFirst(CAPS, cfg().explore),
        cfg=cfg(120, avoid_patterns=["(?i)bozuk|web"], stuck_after_actions=4),
        oracles=[CrashOracle(), UiStuckOracle()],
    )
    stuck = [r for r in recoveries(events) if r["reason"] == "ui_stuck" and r["step"] == "back"]
    assert stuck
    assert stuck[0]["undelivered"] > 0
    assert not [f for f in result.findings if f.rule_id == "UX-STUCK-001"]


def test_crash_loop_cleared_by_clear_data_and_run_continues(tmp_path: Path) -> None:
    config = cfg(120, avoid_patterns=["(?i)kiosk|web"])
    result, events, orch = run_fake(
        tmp_path, TRAPS, strategy=UnvisitedFirst(CAPS, config.explore), cfg=config
    )
    steps = [r["step"] for r in recoveries(events)]
    assert "crash_loop_detected" in steps
    assert steps[steps.index("crash_loop_detected") + 1] == "clear_data"
    loop = [f for f in result.findings if "Çökme döngüsü" in f.title]
    assert len(loop) >= 1
    assert loop[0].rule_id == "STAB-CRASH-003"
    assert result.reason == "budget_exhausted"  # koşu kilitlenmedi
    assert orch.ladder.crash_loops >= 1


def test_driver_error_triggers_reconnect_and_gives_up_without_support(tmp_path: Path) -> None:
    from aegis.core.errors import DriverError

    class Flaky(FakeDriver):
        calls = 0

        def get_screen(self):  # type: ignore[no-untyped-def]
            Flaky.calls += 1
            if Flaky.calls == 5:
                raise DriverError("uiautomator yanıt vermiyor")
            return super().get_screen()

    driver = Flaky(TRAPS, helpers.FakeClock())
    result, events, _ = run_fake(tmp_path, TRAPS, driver=driver, cfg=cfg(10))
    [step] = [r for r in recoveries(events) if r["reason"] == "driver_error"]
    assert step["step"] == "reconnect"
    assert step["ok"] is False
    assert result.reason == "driver_unresponsive"


# ---------------------------------------------------------------- keşif kalitesi
@pytest.mark.parametrize("seed", [1, 2, 3])
def test_unvisited_first_finds_more_screens_than_random_walk(tmp_path: Path, seed: int) -> None:
    config = cfg(120)
    _, _, a = run_fake(
        tmp_path, DEEP, seed=seed, strategy=UnvisitedFirst(CAPS, config.explore), cfg=config, name="uf.jsonl"
    )
    _, _, b = run_fake(
        tmp_path, DEEP, seed=seed, strategy=RandomWalk(CAPS, config.explore), cfg=config, name="rw.jsonl"
    )
    screens_uf = len(a.graph.target_screens)
    screens_rw = len(b.graph.target_screens)
    assert screens_uf >= 1.3 * screens_rw, (screens_uf, screens_rw)


def test_error_text_on_screen_is_ux_finding(tmp_path: Path) -> None:
    model: dict[str, Any] = {
        "app_id": "com.t",
        "start": "home",
        "screens": {
            "home": {"elements": [{"id": "go", "type": "button", "text": "Gönder", "goto": "err"}]},
            "err": {
                "window": ".Main",
                "elements": [{"id": "msg", "type": "text", "text": "Beklenmeyen bir hata oluştu"}],
            },
        },
    }
    result, _, _ = run_fake(
        tmp_path, model, strategy=UnvisitedFirst(CAPS), cfg=cfg(10), oracles=[ErrorDialogOracle()]
    )
    [finding] = result.findings
    assert finding.rule_id == "UX-ERRDLG-001"
    assert "hata oluştu" in finding.title


def test_screen_graph_exported_and_recovery_actions_not_in_templates(tmp_path: Path) -> None:
    _, events, orch = run_fake(tmp_path, GATE, strategy=UnvisitedFirst(CAPS), cfg=cfg(60, LOGIN_FLOW))
    graph = orch.graph.to_json()
    assert graph["root"] is not None
    assert len([n for n in graph["nodes"] if n["is_target_app"]]) >= 3
    assert all(a.origin != "recovery" for a in orch.graph.templates.values())
    finished = events[-1]
    assert finished.data["graph"]["screens"] == len(orch.graph.target_screens)
    observed = [e for e in events if e.kind == "screen_observed"]
    assert all("abstraction_level" in e.data for e in observed)
    assert any(
        ActionType.BACK.value == e.data["action"]["type"] for e in events if e.kind == "action_planned"
    )


def test_repeated_driver_errors_restart_the_app(tmp_path: Path) -> None:
    """(W9) Yeniden bağlanma başarılı ama okuma art arda düşüyorsa (donmuş uygulamada UIA zaman aşımı) motor
    yalnız yeniden bağlanıp pes etmez: ikinci ardışık sürücü hatasında uygulamayı yeniden başlatır."""
    from aegis.core.errors import DriverError

    class Sticky(FakeDriver):
        calls = 0

        def get_screen(self):  # type: ignore[no-untyped-def]
            Sticky.calls += 1
            if 5 <= Sticky.calls <= 6:
                raise DriverError("UIA çağrısı zaman aşımına uğradı")
            return super().get_screen()

        def reconnect(self) -> bool:
            return True

    driver = Sticky(TRAPS, helpers.FakeClock())
    result, events, _ = run_fake(tmp_path, TRAPS, driver=driver, cfg=cfg(10))
    steps = [(r["reason"], r["step"]) for r in recoveries(events)]
    assert steps[:3] == [
        ("driver_error", "reconnect"),
        ("driver_error", "reconnect"),
        ("driver_error", "restart"),
    ]
    assert result.reason == "budget_exhausted"
