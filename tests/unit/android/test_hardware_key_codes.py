"""Android donanım tuş kodları ve HARDWARE_KEYS yeteneği testleri."""

from __future__ import annotations

from pathlib import Path

import pytest

from aegis.core.models import ActionType, Capability
from aegis.drivers.android.driver import BASE_CAPABILITIES

from .test_input import action, make, screen

REPO_ROOT = Path(__file__).resolve().parents[3]


@pytest.mark.parametrize(
    ("key", "expected_press"),
    [
        ("dpad_down", "down"),
        ("dpad_left", "left"),
        ("volume_up", "volume_up"),
        ("volume_down", "volume_down"),
    ],
)
def test_hardware_key_presses_u2_key(key: str, expected_press: str) -> None:
    """Donanım tuşları uiautomator2 press çağrısına beklenen adla çevrilir."""
    performer, device, adb = make()
    result = performer.perform(action(ActionType.KEY, key=key), screen())
    assert result.ok
    assert device.log == [("press", expected_press)]
    assert adb.calls == []


@pytest.mark.parametrize(
    ("key", "expected_keycode"),
    [
        ("dpad_down", "KEYCODE_DPAD_DOWN"),
        ("dpad_left", "KEYCODE_DPAD_LEFT"),
        ("volume_up", "KEYCODE_VOLUME_UP"),
        ("volume_down", "KEYCODE_VOLUME_DOWN"),
    ],
)
def test_hardware_key_falls_back_to_adb_keyevent(key: str, expected_keycode: str) -> None:
    """u2 press hata verirse adb shell input keyevent yedeği doğru keycode ile çağrılır."""
    performer, device, adb = make()
    device.fail.add("press")
    result = performer.perform(action(ActionType.KEY, key=key), screen())
    assert result.ok
    assert adb.calls == [("shell", f"input keyevent {expected_keycode}")]


def test_android_base_capabilities_include_hardware_keys() -> None:
    """AndroidDriver temel yetenek kümesinde HARDWARE_KEYS bulunur."""
    assert Capability.HARDWARE_KEYS in BASE_CAPABILITIES


@pytest.mark.parametrize(
    "driver_relpath",
    [
        "src/aegis/drivers/windows/driver.py",
        "src/aegis/drivers/ios/driver.py",
    ],
)
def test_non_android_drivers_omit_hardware_keys(driver_relpath: str) -> None:
    """Windows ve iOS sürücülerinin kaynak metninde HARDWARE_KEYS geçmez."""
    source = (REPO_ROOT / driver_relpath).read_text(encoding="utf-8")
    assert "HARDWARE_KEYS" not in source
