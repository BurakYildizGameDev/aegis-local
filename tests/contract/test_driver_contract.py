"""Sürücü sözleşme testleri — her sürücü (Fake; A4'te Android, `-m device`) aynı testleri geçer.

ADR 0002: arayüzden yalnızca serileştirilebilir core modelleri geçer. ADR 0005: yetenekler
`Capability` kümesidir. TDD-2 §5: teardown idempotent, drain_events bloklamaz, desteklenmeyen
aksiyon UNSUPPORTED döner.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from pydantic import BaseModel

from aegis.core.clock import FakeClock
from aegis.core.models import (
    Action,
    ActionResult,
    ActionType,
    AppInfo,
    Capability,
    DeviceInfo,
    Platform,
    PreflightReport,
    ResetLevel,
    ScreenState,
    TargetSpec,
    TelemetrySnapshot,
)
from aegis.drivers.base import UNSUPPORTED, BaseDriver
from aegis.drivers.fake.app_model import load_app_model
from aegis.drivers.fake.driver import FakeDriver

NOTES = Path(__file__).resolve().parents[1] / "fixtures" / "fake_apps" / "notes.yaml"
TARGET = TargetSpec(artifact_path=NOTES, platform=Platform.FAKE)

DriverFactory = Callable[[], BaseDriver]
FACTORIES: dict[str, DriverFactory] = {
    "fake": lambda: FakeDriver(load_app_model(NOTES), FakeClock()),
}


@pytest.fixture(params=sorted(FACTORIES))
def driver(request: pytest.FixtureRequest) -> Iterator[BaseDriver]:
    instance = FACTORIES[request.param]()
    yield instance
    instance.teardown()


def roundtrip(model: BaseModel) -> None:
    assert type(model).model_validate_json(model.model_dump_json()) == model


def test_static_contract(driver: BaseDriver) -> None:
    assert isinstance(driver.platform, Platform)
    caps = driver.capabilities()
    assert isinstance(caps, frozenset)
    assert all(isinstance(c, Capability) for c in caps)
    report = driver.preflight()
    assert isinstance(report, PreflightReport)
    roundtrip(report)
    info = driver.device_info()
    assert isinstance(info, DeviceInfo)
    roundtrip(info)


def test_teardown_before_setup_and_idempotent(driver: BaseDriver) -> None:
    driver.teardown()
    driver.teardown()


def test_lifecycle(driver: BaseDriver) -> None:
    app = driver.setup(TARGET, None)
    assert isinstance(app, AppInfo)
    roundtrip(app)
    driver.launch()
    screen = driver.get_screen()
    assert isinstance(screen, ScreenState)
    assert screen.is_target_app
    roundtrip(screen)
    telemetry = driver.collect_telemetry()
    assert isinstance(telemetry, TelemetrySnapshot)
    assert telemetry.process_alive
    roundtrip(telemetry)
    events = driver.drain_events()
    assert isinstance(events, list)
    assert driver.drain_events() == []
    driver.watch_strings(("AGC-x",))
    driver.reset_app_state(ResetLevel.RESTART)
    assert driver.get_screen().is_target_app
    driver.teardown()
    driver.teardown()


def test_perform_returns_matching_results(driver: BaseDriver) -> None:
    driver.setup(TARGET, None)
    driver.launch()
    screen = driver.get_screen()
    clickable = next(e for e in screen.elements if e.clickable)
    actions = [
        Action(action_id="C1", type=ActionType.TAP, target=clickable.locator, origin="explorer"),
        Action(action_id="C2", type=ActionType.BACK, origin="explorer"),
        Action(action_id="C3", type=ActionType.WAIT, params={"ms": 10}, origin="explorer"),
    ]
    for action in actions:
        result = driver.perform(action)
        assert isinstance(result, ActionResult)
        assert result.action_id == action.action_id
        assert result.started_at <= result.ended_at
        roundtrip(result)


def test_unsupported_or_failed_actions_do_not_raise(driver: BaseDriver) -> None:
    driver.setup(TARGET, None)
    driver.launch()
    for kind in ActionType:
        result = driver.perform(Action(action_id="X", type=kind, origin="explorer"))
        assert result.action_id == "X"
        if not result.ok:
            assert result.error_code
        if result.error_code == UNSUPPORTED:
            assert not result.ok
        if not driver.get_screen().is_target_app:
            driver.launch()
