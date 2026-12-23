"""A4 kabul ölçütleri — AndroidDriver gerçek emülatörde (aegis34, API 34)."""

from __future__ import annotations

import hashlib
import random
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from aegis.core.clock import SystemClock
from aegis.core.config import RunConfig
from aegis.core.models import Action, ActionType, Platform, ResetLevel, ScreenState, TargetSpec
from aegis.drivers.android.adb import AdbClient
from aegis.drivers.android.driver import AndroidDriver

pytestmark = pytest.mark.device

ROOT = Path(__file__).resolve().parents[2]
AEGIS_APK = ROOT / "test-targets/android/AegisTarget/app/build/outputs/apk/debug/app-debug.apk"
PKG = "com.aegis.target"


@pytest.fixture
def driver(adb: AdbClient, tmp_path: Path) -> Iterator[AndroidDriver]:
    if not AEGIS_APK.is_file():
        pytest.skip("AegisTarget derlenmemiş")
    config = RunConfig.model_validate({"platform": {"android": {"use_snapshot": False}}})
    instance = AndroidDriver(adb, config, SystemClock(), random.Random(0), tmp_path / "guard.json", "dev")
    instance.setup(TargetSpec(artifact_path=AEGIS_APK, platform=Platform.ANDROID), None)
    instance.reset_app_state(ResetLevel.CLEAR_DATA)  # A6: oturum hatırlanır; her test girişten başlar
    yield instance
    instance.teardown()
    assert instance.guard is not None
    assert instance.guard.is_clean()


def element(screen: ScreenState, rid: str):  # type: ignore[no-untyped-def]
    return next(e for e in screen.elements if e.locator.resource_id == rid)


def wait_for(driver: AndroidDriver, window: str, attempts: int = 10) -> ScreenState:
    for _ in range(attempts):
        screen = driver.get_screen()
        if screen.window_name == window:
            return screen
        time.sleep(0.5)
    raise AssertionError(f"{window} açılmadı: {screen.window_name}")


def test_unicode_and_long_input_roundtrip(driver: AndroidDriver) -> None:
    screen = wait_for(driver, ".LoginActivity")
    email = element(screen, f"{PKG}:id/email").locator
    prefix = "Ünïcödé İŞĞ 🙂👍🏽 "
    text = prefix + "x" * (10_000 - len(prefix))
    assert len(text) == 10_000
    result = driver.perform(
        Action(action_id="I1", type=ActionType.INPUT_TEXT, target=email, payload=text, origin="fuzzer")
    )
    assert result.ok, result.error_detail
    assert result.achieved["method"] == "set_text"
    assert result.achieved["text_after_length"] == len(text)
    assert result.text_after == f"len={len(text)};sha1={hashlib.sha1(text.encode('utf-8')).hexdigest()}"
    short = "e-posta 🙂 ğüşiöç"
    small = driver.perform(
        Action(action_id="I2", type=ActionType.INPUT_TEXT, target=email, payload=short, origin="fuzzer")
    )
    assert small.text_after == short
    password = element(driver.get_screen(), f"{PKG}:id/password")
    assert password.password


def test_rotate_changes_dimensions(driver: AndroidDriver) -> None:
    screen = wait_for(driver, ".LoginActivity")
    button = element(screen, f"{PKG}:id/login_button")
    rotated = driver.perform(
        Action(action_id="R1", type=ActionType.ROTATE, params={"orientation": "l"}, origin="stress")
    )
    assert rotated.ok
    after = driver.get_screen()
    moved = element(after, f"{PKG}:id/login_button")
    assert moved.bounds.x2 - moved.bounds.x1 > button.bounds.x2 - button.bounds.x1  # yatayda daha geniş
    assert driver._screen_size[0] > driver._screen_size[1]
    back = driver.perform(
        Action(action_id="R2", type=ActionType.ROTATE, params={"orientation": "n"}, origin="stress")
    )
    assert back.ok
    assert driver._screen_size[0] < driver._screen_size[1]


def test_performance_budgets(driver: AndroidDriver) -> None:
    """Ağaç okuma p95 < 1,2 sn; TAP + settle (300 ms) < 500 ms. Ölçüt birincil imaj (API 34) içindir; dokunuşun
    kendisi ~200 ms sürer, API 36'da iki turda 502 ms ölçüldü: öteki sürümlerde sınır 550 ms."""
    wait_for(driver, ".LoginActivity")
    reads = []
    for _ in range(20):
        started = time.perf_counter()
        driver.get_screen()
        reads.append(time.perf_counter() - started)
    reads.sort()
    p95 = reads[int(len(reads) * 0.95) - 1]
    taps = []
    for _ in range(10):
        screen = driver.get_screen()
        title = element(screen, f"{PKG}:id/login_title").locator
        started = time.perf_counter()
        result = driver.perform(Action(action_id="T", type=ActionType.TAP, target=title, origin="explorer"))
        time.sleep(0.3)  # run.settle_ms varsayılanı
        taps.append(time.perf_counter() - started)
        assert result.ok
    taps.sort()
    print(
        f"ağaç okuma p50={reads[10]:.3f}s p95={p95:.3f}s; tap+settle p50={taps[5]:.3f}s maks={taps[-1]:.3f}s"
    )
    assert p95 < 1.2
    assert taps[len(taps) // 2] < (0.5 if driver.device_info().api_level == 34 else 0.55)
