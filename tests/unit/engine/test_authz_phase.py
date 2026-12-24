"""AUTHZ fazı: ikinci kullanıcı girişi, bulgu, kanıt, rapor, kapsam ihlali (A15, ADR 0008)."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from aegis.core.authz import AuthzAnswer, AuthzCheck, AuthzIdentity, AuthzOutcome, AuthzVerdict
from aegis.core.clock import FakeClock
from aegis.core.config import RunConfig
from aegis.core.errors import DriverTimeout, ScopeViolation
from aegis.core.events import RunEvent
from aegis.core.findings import Severity
from aegis.core.models import (
    Action,
    ActionResult,
    DeviceEvent,
    DeviceEventType,
    ResetLevel,
    ScreenState,
)
from aegis.core.rundir import RunDir
from aegis.core.severity import SeverityRules
from aegis.drivers.fake.app_model import FakeAppModel
from aegis.drivers.fake.driver import FakeDriver
from aegis.engine.orchestrator import RunResult
from aegis.oracles.base import Oracle
from aegis.oracles.crash import CrashOracle
from aegis.oracles.network.authz import AuthzOracle
from aegis.reporting.builder import LIMITATION_NO_AUTHZ, build_report
from aegis.reporting.html_report import render_html

from .helpers import run_fake
from .test_network_capture import FakeCapture

MODEL: dict[str, Any] = {
    "app_id": "com.t",
    "start": "login",
    "screens": {
        "login": {
            "window": ".Login",
            "elements": [
                {"id": "email", "type": "input"},
                {"id": "enter", "type": "button", "goto": "home", "finish": True},
            ],
        },
        "home": {"window": ".Main", "elements": [{"id": "go", "type": "button"}]},
    },
}


def flow(user: str, when: list[str]) -> dict[str, Any]:
    return {
        "when": when,
        "only_if": {"element": {"resource_id": "enter"}},
        "steps": [
            {"action": "input_text", "locator": {"resource_id": "email"}, "value": f"{user}@x.test"},
            {"action": "tap", "locator": {"resource_id": "enter"}},
        ],
    }


FLOWS = {
    "login_user_a": flow("ayse", ["after_launch", "after_clear_data"]),
    "login_user_b": flow("burak", ["authz_user_b"]),
}


def checked(verdict: AuthzVerdict, path: str = "/notes/{id}") -> AuthzCheck:
    ok = AuthzAnswer(status=200, similarity=1.0, canary=verdict is AuthzVerdict.IDOR_CONFIRMED)
    return AuthzCheck(
        method="GET",
        scheme="https",
        host="api.test",
        port=443,
        path_template=path,
        path=path.replace("{id}", "7"),
        resource=True,
        verdict=verdict,
        reason="sınama",
        source_flow_id="N000001",
        answers={AuthzIdentity.USER_A: ok, AuthzIdentity.USER_B: ok, AuthzIdentity.ANONYMOUS: ok},
    )


class FakeAuthz:
    def __init__(self, *checks: AuthzCheck, ready_after: int = 1, error: Exception | None = None) -> None:
        self.checks = checks
        self.ready_after = ready_after
        self.error = error
        self.calls: list[str] = []
        self.polls = 0

    def freeze_user_a(self) -> None:
        self.calls.append("freeze")

    def start_user_b(self) -> None:
        self.calls.append("start_b")

    def drop_user_b(self) -> None:
        self.calls.append("drop_b")

    def user_b_ready(self) -> bool:
        self.polls += 1
        return self.polls > self.ready_after

    def run(self, should_stop: Callable[[], bool]) -> AuthzOutcome:
        self.calls.append("run")
        if self.error is not None:
            raise self.error
        failed = sum(c.verdict.failed for c in self.checks)
        summary = {
            "planned": len(self.checks),
            "tested": len(self.checks),
            "failed": failed,
            "inconclusive": 0,
            "requests": 3,
            "rate_limit_rps": 2,
            "user_b": True,
            "skipped": {"out_of_scope": 2},
        }
        return AuthzOutcome(checks=self.checks, summary=summary)


class Driver(FakeDriver):
    def __init__(self, log: list[str]) -> None:
        super().__init__(FakeAppModel.model_validate(MODEL), FakeClock())
        self.log = log
        self.late_crashes = 0  # veri silindikten sonra ulaşan çökme kaydı sayısı
        self.timeouts = 0  # veri silinirken yanıt vermeyen cihaz komutu sayısı

    def reset_app_state(self, level: ResetLevel) -> None:
        self.log.append(f"reset:{level.value}")
        super().reset_app_state(level)
        if level is ResetLevel.CLEAR_DATA and self.timeouts:
            self.timeouts -= 1
            raise DriverTimeout("am start -W 60 sn yanıt vermedi")
        if level is ResetLevel.CLEAR_DATA and self.late_crashes:
            self.late_crashes -= 1
            self._events.append(
                DeviceEvent(
                    type=DeviceEventType.CRASH_MANAGED,
                    timestamp=self.clock.now(),
                    summary="kotlin.UninitializedPropertyAccessException: draft",
                    raw="FATAL EXCEPTION: main",
                    metadata={"exception": "kotlin.UninitializedPropertyAccessException"},
                )
            )


def run(
    tmp_path: Path,
    authz: FakeAuthz,
    *,
    flows: dict[str, Any] | None = None,
    stop: bool = False,
    late_crashes: int = 0,
    timeouts: int = 0,
    driver: Driver | None = None,
    oracles: list[Oracle] | None = None,
) -> tuple[RunResult, list[RunEvent]]:
    driver = driver or Driver(authz.calls)
    driver.late_crashes = late_crashes
    driver.timeouts = timeouts
    cfg = RunConfig.model_validate(
        {
            "run": {"duration_s": 20, "settle_ms": 100},
            "network": {"enabled": True},
            "setup_flows": FLOWS if flows is None else flows,
        }
    )

    def attach(orchestrator: Any) -> None:
        orchestrator.authz = authz
        if stop:
            orchestrator.request_stop()

    result, events, _ = run_fake(
        tmp_path,
        MODEL,
        cfg=cfg,
        driver=driver,
        oracles=oracles or [AuthzOracle()],
        severity=SeverityRules({"AUTHZ-*": Severity.CRITICAL, "STAB-*": Severity.HIGH}),
        capture=FakeCapture(),
        evidence_root=tmp_path,
        on_orchestrator=attach,
    )
    (tmp_path / "run.json").write_text("{}", encoding="utf-8")
    return result, events


def typed(events: list[RunEvent]) -> list[str]:
    actions = [e.data["action"] for e in events if e.kind == "action_planned"]
    return [a["payload"] for a in actions if a.get("origin") == "setup_flow" and a.get("payload")]


def test_second_user_logs_in_on_clean_data(tmp_path: Path) -> None:
    authz = FakeAuthz(checked(AuthzVerdict.IDOR_CONFIRMED), checked(AuthzVerdict.PROTECTED, "/a/{id}"))
    result, events = run(tmp_path, authz)
    assert result.reason == "budget_exhausted", result.error
    assert authz.calls[-4:] == [
        "freeze",
        "reset:clear_data",
        "start_b",
        "run",
    ]  # A, veri silinmeden sabitlenir
    assert typed(events)[-1] == "burak@x.test"
    assert "ayse@x.test" in typed(events)[:-1]
    phases = [e.data["to"] for e in events if e.kind == "phase_changed"]
    assert phases[-2:] == ["authz", "teardown"]

    (finding,) = result.findings
    assert (finding.rule_id, finding.repro, finding.related_action_ids) == ("AUTHZ-IDOR-001", None, ())
    report = build_report(RunDir(tmp_path))
    (found,) = report.findings
    (evidence,) = found.evidence
    assert json.loads((tmp_path / evidence.path).read_text(encoding="utf-8"))["verdict"] == "idor_confirmed"
    rows = report.network["authz"]["checks"]
    assert [r["endpoint"] for r in rows] == [
        "GET https://api.test:443/notes/{id}",
        "GET https://api.test:443/a/{id}",
    ]
    assert rows[0]["statuses"] == {"user_a": 200, "user_b": 200, "anonymous": 200}
    assert LIMITATION_NO_AUTHZ not in report.limitations
    assert any("2 uç noktaya istek gönderilmedi" in note for note in report.limitations)
    html = render_html(report, RunDir(tmp_path))
    assert "<h2>Yetkilendirme</h2>" in html
    assert "AÇIK (kesin)" in html


@pytest.mark.parametrize(("flows", "ready_after"), [({"login_user_a": FLOWS["login_user_a"]}, 99), (None, 0)])
def test_app_data_is_kept_when_login_is_not_needed(
    tmp_path: Path, flows: dict[str, Any] | None, ready_after: int
) -> None:
    """B için akış yoksa ya da kimliği kapsam dosyasında verildiyse uygulama verisi silinmez."""
    authz = FakeAuthz(ready_after=ready_after)
    run(tmp_path, authz, flows=flows)
    assert authz.calls == ["freeze", "run"]


def test_skipped_login_is_not_a_second_user(tmp_path: Path) -> None:
    """Uygulama A'nın oturumunu kendisi geri açarsa (giriş ekranı gelmez) yeni token B'nin sayılmaz."""
    unreachable = {**FLOWS["login_user_b"], "only_if": {"element": {"resource_id": "yok"}}}
    authz = FakeAuthz()
    run(tmp_path, authz, flows={**FLOWS, "login_user_b": unreachable})
    assert authz.calls[-4:] == ["reset:clear_data", "start_b", "drop_b", "run"]


def test_one_late_crash_does_not_cancel_the_login(tmp_path: Path) -> None:
    """Ölçülen hata: stresten kalan çökme kaydı girişe denk geldi, T17 denenmeden geçildi."""
    authz = FakeAuthz(checked(AuthzVerdict.IDOR_CONFIRMED))
    result, events = run(tmp_path, authz, late_crashes=1)
    assert authz.calls[-5:] == ["freeze", "reset:clear_data", "reset:clear_data", "start_b", "run"]
    assert typed(events)[-1] == "burak@x.test"
    assert [f.rule_id for f in result.findings if f.rule_id.startswith("AUTHZ")] == ["AUTHZ-IDOR-001"]


def test_one_device_timeout_does_not_cancel_the_login(tmp_path: Path) -> None:
    """Ölçülen hata: `am start -W` 60 sn yanıt vermedi, T17 denenmeden geçildi."""
    authz = FakeAuthz(checked(AuthzVerdict.IDOR_CONFIRMED))
    result, events = run(tmp_path, authz, timeouts=1)
    assert authz.calls[-5:] == ["freeze", "reset:clear_data", "reset:clear_data", "start_b", "run"]
    assert typed(events)[-1] == "burak@x.test"
    assert [f.rule_id for f in result.findings if f.rule_id.startswith("AUTHZ")] == ["AUTHZ-IDOR-001"]


def test_unresponsive_device_is_reported_as_missing_login(tmp_path: Path) -> None:
    authz = FakeAuthz(checked(AuthzVerdict.PROTECTED))
    run(tmp_path, authz, timeouts=2)
    assert authz.calls[-3:] == ["reset:clear_data", "reset:clear_data", "run"]
    assert any("60 sn yanıt vermedi" in note for note in build_report(RunDir(tmp_path)).limitations)


def test_crashing_app_is_reported_as_missing_login(tmp_path: Path) -> None:
    authz = FakeAuthz(checked(AuthzVerdict.PROTECTED))
    run(tmp_path, authz, late_crashes=2)
    assert authz.calls[-2:] == ["drop_b", "run"]
    assert any("girişi yapılamadı" in note for note in build_report(RunDir(tmp_path)).limitations)


def test_missing_second_session_does_not_block(tmp_path: Path) -> None:
    result, _ = run(tmp_path, FakeAuthz(checked(AuthzVerdict.NO_AUTH), ready_after=10_000))
    assert [f.rule_id for f in result.findings] == ["AUTHZ-NOAUTH-001"]


def test_scope_violation_stops_the_run(tmp_path: Path) -> None:
    result, events = run(tmp_path, FakeAuthz(error=ScopeViolation("evil.test kapsam dışında")))
    assert result.reason == "error"
    assert "ScopeViolation" in (result.error or "")
    assert events[-1].kind == "run_finished"


def test_other_failures_keep_the_run(tmp_path: Path) -> None:
    result, _ = run(tmp_path, FakeAuthz(error=ValueError("bozuk kayıt")))
    assert result.reason == "budget_exhausted"
    assert any("bozuk kayıt" in note for note in build_report(RunDir(tmp_path)).limitations)


def test_interrupted_run_sends_nothing(tmp_path: Path) -> None:
    authz = FakeAuthz(checked(AuthzVerdict.NO_AUTH))
    result, _ = run(tmp_path, authz, stop=True)
    assert result.reason == "interrupted"
    assert authz.calls == []


class _LastActionCrashes(Driver):
    """Eylemin çökme kaydı, ekran bir kez okununca ya da uygulama yeniden açılınca ulaşır (T16 ölçümü)."""

    unseen = False
    crashed = False

    def perform(self, action: Action) -> ActionResult:
        self.unseen = True
        return super().perform(action)

    def get_screen(self) -> ScreenState:
        if self.clock.now() >= 20:
            self._crash()
        self.unseen = False
        return super().get_screen()

    def reset_app_state(self, level: ResetLevel) -> None:
        super().reset_app_state(level)
        if level is ResetLevel.CLEAR_DATA:
            self._crash()

    def _crash(self) -> None:
        if self.unseen and not self.crashed:
            self.crashed = True
            self._events.append(
                DeviceEvent(
                    type=DeviceEventType.CRASH_MANAGED,
                    timestamp=self.clock.now(),
                    summary="kotlin.UninitializedPropertyAccessException: draft",
                    raw="FATAL EXCEPTION: main",
                    metadata={"exception": "kotlin.UninitializedPropertyAccessException"},
                )
            )


def test_crash_of_the_last_action_is_not_blamed_on_the_relaunch(tmp_path: Path) -> None:
    authz = FakeAuthz(checked(AuthzVerdict.IDOR_CONFIRMED))
    result, _ = run(tmp_path, authz, driver=_LastActionCrashes(authz.calls), oracles=[CrashOracle()])
    assert [f.rule_id for f in result.findings] == ["STAB-CRASH-001"]
