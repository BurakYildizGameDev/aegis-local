"""Gerçek simülatörde sürücü (`-m ios`): bilinen hatalar doğru olaya dönüşüyor mu? (Faz 19b)

`AEGIS_IOS_APP`: hatalı AegisNotlar.app; `AEGIS_IOS_SIMULATOR`: açık bir simülatörün UDID'si."""

from __future__ import annotations

import os
import random
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from aegis.core.clock import SystemClock
from aegis.core.config import RunConfig
from aegis.core.models import (
    Action,
    ActionResult,
    ActionType,
    DeviceEvent,
    DeviceEventType,
    Platform,
    ResetLevel,
    ScreenState,
    TargetSpec,
    UIElement,
)
from aegis.drivers.ios.driver import IosDriver

pytestmark = [pytest.mark.ios, pytest.mark.timeout(1200)]


class Phone:
    def __init__(self, driver: IosDriver) -> None:
        self.driver = driver

    def screen(self, title: str | None = None) -> ScreenState:
        for _ in range(20):
            screen = self.driver.get_screen()
            if title is None or screen.window_name == title:
                return screen
            time.sleep(0.5)
        raise AssertionError(f"{title!r} açılmadı: {screen.window_name!r}, {screen.foreground_app}")

    def find(self, identifier: str) -> UIElement:
        screen = self.driver.get_screen()
        found = [e for e in screen.elements if e.locator.resource_id == identifier]
        assert found, f"{identifier} yok: {[e.locator.resource_id or e.text for e in screen.elements]}"
        return found[0]

    def act(self, kind: ActionType, identifier: str | None = None, **more: object) -> ActionResult:
        target = self.find(identifier).locator if identifier else None
        result = self.driver.perform(
            Action.model_validate(
                {"action_id": "A1", "type": kind, "target": target, "origin": "explorer", **more}
            )
        )
        assert result.ok, result
        return result

    def tap(self, identifier: str) -> ActionResult:
        return self.act(ActionType.TAP, identifier)

    def events(self, kind: DeviceEventType, wait_s: float = 10) -> list[DeviceEvent]:
        deadline = time.monotonic() + wait_s
        while True:
            found = [e for e in self.driver.drain_events() if e.type is kind]
            if found or time.monotonic() > deadline:
                return found
            time.sleep(0.5)


@pytest.fixture(scope="module")
def phone(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Phone]:
    app, udid = os.environ.get("AEGIS_IOS_APP"), os.environ.get("AEGIS_IOS_SIMULATOR")
    if not app or not udid:
        pytest.skip("AEGIS_IOS_APP ve AEGIS_IOS_SIMULATOR gerekli")
    config = RunConfig.model_validate({"platform": {"ios": {"simulator": udid}}})
    driver = IosDriver(config, SystemClock(), tmp_path_factory.mktemp("kosu"), "test")
    try:
        info = driver.setup(TargetSpec(artifact_path=Path(app), platform=Platform.IOS), None)
        assert info.app_id == "test.aegis.notlar"
        yield Phone(driver)
    finally:
        driver.teardown()


@pytest.fixture(autouse=True)
def _fresh(phone: Phone) -> None:
    phone.driver.launch()
    phone.screen("Notlar")
    phone.driver.drain_events()


def test_navigation_and_back(phone: Phone) -> None:
    phone.tap("ayarlar")
    screen = phone.screen("Ayarlar")
    switch = next(e for e in screen.elements if e.locator.resource_id == "bildirim")
    assert switch.checkable
    assert not switch.checked
    assert phone.act(ActionType.BACK).achieved["method"] == "back_button"
    assert phone.screen("Notlar").is_target_app


def test_text_goes_in_and_comes_back(phone: Phone) -> None:
    phone.tap("yeniNot")
    phone.screen("Not")
    result = phone.act(ActionType.INPUT_TEXT, "notBasligi", payload="Merhaba ĞÜŞİ 1")
    assert result.text_after == "Merhaba ĞÜŞİ 1"
    phone.tap("notKaydet")
    assert phone.find("durum").text == "14 harf kaydedildi"
    phone.act(ActionType.CLEAR_TEXT, "notBasligi")
    assert phone.find("notBasligi").text == ""
    phone.act(ActionType.INPUT_TEXT, "notBasligi", payload="satır 1\nsatır 2")  # "Return" alanı kapatır


def test_landscape_password_does_not_go_into_the_email(phone: Phone) -> None:
    """Yatayda klavye parola alanını örter: klavye kapanmazsa parola e-posta alanına yazılırdı."""
    phone.tap("hesap")
    phone.screen("Hesap")
    phone.act(ActionType.ROTATE)
    try:
        for _ in range(3):
            phone.act(ActionType.INPUT_TEXT, "eposta", payload="a@example.com")
            for _ in range(10):  # kapanma animasyonu
                phone.driver.get_screen()
                if not phone.driver.keyboard:
                    break
                time.sleep(0.2)
            assert not phone.driver.keyboard
            phone.act(ActionType.INPUT_TEXT, "parola", payload="Gizli.123")
            assert phone.find("eposta").text == "a@example.com"
            assert len(phone.find("parola").text) == 9
    finally:
        phone.act(ActionType.ROTATE)


def test_uncaught_exception(phone: Phone) -> None:
    phone.tap("yeniNot")
    phone.screen("Not")
    phone.act(ActionType.INPUT_TEXT, "notBasligi", payload="a" * 60)
    phone.tap("notKaydet")
    crash = phone.events(DeviceEventType.CRASH_MANAGED)
    assert len(crash) == 1
    assert crash[0].summary.startswith("NSRangeException")
    assert "at AegisNotlar!-[NotEkrani kaydet]" in crash[0].raw
    assert not phone.driver.collect_telemetry().process_alive


def test_memory_error(phone: Phone) -> None:
    phone.tap("ayarlar")
    phone.screen("Ayarlar")
    phone.tap("esitle")
    crash = phone.events(DeviceEventType.CRASH_NATIVE, 30)
    assert len(crash) == 1
    assert crash[0].metadata["signal"] == "SIGSEGV"


def test_frozen_app(phone: Phone) -> None:
    phone.tap("ayarlar")
    phone.screen("Ayarlar")
    phone.tap("rapor")
    phone.driver.get_screen()
    frozen = phone.events(DeviceEventType.ANR, 1)
    assert len(frozen) == 1, phone.driver.drain_notices()
    assert "AegisNotlar!-[AyarEkrani rapor]" in frozen[0].raw
    time.sleep(10)
    assert phone.screen("Ayarlar").tree_available


def test_password_in_log_and_storage(phone: Phone) -> None:
    secret = f"Agc!{random.Random(7).randrange(10**6):06d}"
    phone.driver.watch_strings((secret,))
    phone.tap("hesap")
    phone.screen("Hesap")
    typed = phone.act(ActionType.INPUT_TEXT, "parola", payload=secret)
    assert typed.text_after is None
    phone.tap("girisYap")
    assert secret in phone.events(DeviceEventType.LOG_MATCH)[0].raw
    hits: list[str] = []
    for _ in range(20):  # UserDefaults diske gecikmeli yazılır
        hits = [h.location for h in phone.driver.scan_storage((secret,)).hits if h.store == "prefs"]
        if hits:
            break
        time.sleep(1)
    assert hits == ["kayitliParola"]
    phone.driver.reset_app_state(ResetLevel.CLEAR_DATA)
    assert phone.driver.scan_storage((secret,)).hits == ()


def test_rotation_background_and_link(phone: Phone) -> None:
    phone.act(ActionType.ROTATE)
    phone.screen("Notlar")
    width, height = phone.driver.screen_size()
    assert width > height
    phone.act(ActionType.ROTATE)
    phone.act(ActionType.BACKGROUND)
    assert not phone.driver.get_screen().is_target_app
    phone.act(ActionType.FOREGROUND)
    assert phone.screen("Notlar").is_target_app
    phone.act(ActionType.OPEN_DEEP_LINK, payload="aegisnotlar://yeni")
    assert phone.screen("Not").is_target_app


def test_telemetry_screenshot_and_rapid_tap(phone: Phone, tmp_path: Path) -> None:
    phone.tap("ayarlar")
    phone.screen("Ayarlar")
    taps = phone.act(ActionType.RAPID_TAP, "bildirim", params={"count": 6, "interval_ms": 50})
    assert taps.achieved["count"] == 6
    phone.driver.collect_telemetry()
    snapshot = phone.driver.collect_telemetry()
    assert snapshot.process_alive
    assert snapshot.in_foreground
    assert (snapshot.memory_kb or 0) > 10_000
    assert snapshot.cpu_percent is not None
    assert phone.driver.capture_screenshot(tmp_path / "e.png").read_bytes().startswith(b"\x89PNG")
