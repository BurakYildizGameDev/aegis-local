"""Fake sürücünün A7 benzetimleri: log/depolama sızıntısı, alan sınırı, gönderimde tetiklenen hata."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from aegis.core.clock import FakeClock
from aegis.core.models import (
    Action,
    ActionType,
    Capability,
    DeviceEventType,
    Locator,
    Platform,
    ResetLevel,
    TargetSpec,
)
from aegis.drivers.fake.app_model import FakeAppModel
from aegis.drivers.fake.driver import FakeDriver

TARGET = TargetSpec(artifact_path=Path("m.yaml"), platform=Platform.FAKE)


def _model(**extra: Any) -> FakeAppModel:
    return FakeAppModel.model_validate(
        {
            "app_id": "com.t",
            "start": "login",
            "screens": {
                "login": {
                    "window": ".LoginActivity",
                    "elements": [
                        {"id": "email", "type": "input", "hint": "E-posta"},
                        {"id": "password", "type": "input", "password": True},
                        {
                            "id": "login",
                            "type": "button",
                            "text": "Giriş",
                            "logs_inputs": True,
                            "stores_inputs": {"file": "shared_prefs/login.xml"},
                            "goto": "editor",
                        },
                        {
                            "id": "secure",
                            "type": "button",
                            "text": "Güvenli kaydet",
                            "stores_inputs": {"file": "shared_prefs/secure_prefs.xml", "encrypted": True},
                        },
                    ],
                },
                "editor": {
                    "elements": [
                        {"id": "title", "type": "input"},
                        {"id": "short", "type": "input", "max_length": 10},
                        {"id": "save", "type": "button", "text": "Kaydet"},
                    ]
                },
            },
            "bugs": [
                {
                    "id": "T01",
                    "when": {
                        "screen": "editor",
                        "tap": "save",
                        "field": {"element": "title", "length_gt": 50},
                    },
                    "then": "crash_managed",
                    "exception": "java.lang.IllegalArgumentException",
                }
            ],
            **extra,
        }
    )


def act(kind: ActionType, target: str | None = None, payload: str | None = None) -> Action:
    loc = (
        Locator(
            resource_id=target,
            class_name="x",
            structural_path="",
            bounds={"x1": 0, "y1": 0, "x2": 1, "y2": 1},
        )
        if target
        else None
    )
    return Action(action_id="A1", type=kind, target=loc, payload=payload, origin="fuzzer")


@pytest.fixture
def driver() -> FakeDriver:
    d = FakeDriver(_model(), FakeClock())
    d.setup(TARGET, None)
    d.launch()
    return d


def test_logs_inputs_emits_log_match_only_for_watched_values(driver: FakeDriver) -> None:
    driver.watch_strings(("Agc!000000-0001-aa", "AGC-zz"))
    driver.perform(act(ActionType.INPUT_TEXT, "email", "a@b.c"))
    driver.perform(act(ActionType.INPUT_TEXT, "password", "Agc!000000-0001-aa"))
    driver.perform(act(ActionType.TAP, "login"))
    events = driver.drain_events()
    assert [e.type for e in events] == [DeviceEventType.LOG_MATCH]
    assert events[0].metadata["value"] == "Agc!000000-0001-aa"
    assert events[0].metadata["own"] is True
    assert "LoginActivity" in events[0].raw


def test_storage_plain_and_encrypted(driver: FakeDriver) -> None:
    secret = "Agc!000000-0002-bb"
    driver.perform(act(ActionType.INPUT_TEXT, "password", secret))
    driver.perform(act(ActionType.TAP, "secure"))
    scan = driver.scan_storage((secret,))
    assert scan.supported
    assert scan.hits == ()  # şifreli dosyada düz değer yok
    driver.perform(act(ActionType.TAP, "login"))
    scan = driver.scan_storage((secret,))
    assert [(h.path, h.store, h.location) for h in scan.hits] == [
        ("shared_prefs/login.xml", "prefs", "password")
    ]
    assert secret not in scan.hits[0].excerpt
    assert "«…»" in scan.hits[0].excerpt
    driver.reset_app_state(ResetLevel.CLEAR_DATA)
    assert driver.scan_storage((secret,)).hits == ()


def test_not_debuggable_has_no_storage_capability() -> None:
    d = FakeDriver(_model(debuggable=False), FakeClock())
    assert Capability.APP_STORAGE_READ not in d.capabilities()
    assert d.setup(TARGET, None).debuggable is False
    assert d.scan_storage(("x",)).supported is False


def test_max_length_truncates_and_submit_bug_needs_field_state(driver: FakeDriver) -> None:
    driver.perform(act(ActionType.TAP, "login"))
    result = driver.perform(act(ActionType.INPUT_TEXT, "short", "x" * 30))
    assert result.text_after == "x" * 10
    driver.perform(act(ActionType.INPUT_TEXT, "title", "y" * 100))
    assert driver.drain_events() == []  # yalnızca girmek çökertmez
    driver.perform(act(ActionType.TAP, "save"))
    assert [e.type for e in driver.drain_events()] == [DeviceEventType.CRASH_MANAGED]


def test_field_condition_requires_tap_trigger() -> None:
    with pytest.raises(ValueError, match="field"):
        FakeAppModel.model_validate(
            {
                "start": "a",
                "screens": {"a": {"elements": [{"id": "t", "type": "input"}]}},
                "bugs": [
                    {
                        "when": {"screen": "a", "rotate": True, "field": {"element": "t", "length_gt": 1}},
                        "then": "anr",
                    }
                ],
            }
        )
