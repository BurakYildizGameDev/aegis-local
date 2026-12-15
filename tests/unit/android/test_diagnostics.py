from __future__ import annotations

from pathlib import Path

import pytest

from aegis.core.models import DeviceInfo, Platform
from aegis.drivers.android.adb import parse_devices
from aegis.drivers.android.diagnostics import DoctorFacts, diagnose
from aegis.drivers.android.sdk import SdkTools, candidate_roots, find_sdk_tools

from .fakes import fixture

TOOLS = SdkTools(
    Path("C:/android-sdk"),
    Path("C:/android-sdk/platform-tools/adb.exe"),
    Path("C:/android-sdk/emulator/emulator.exe"),
    (Path("C:/android-sdk"),),
)
DEVICE = DeviceInfo(
    platform=Platform.ANDROID,
    device_id="emulator-5554",
    os_version="14",
    api_level=34,
    model="sdk_gphone64_x86_64",
    abi="x86_64",
    screen_width=1080,
    screen_height=2400,
    is_emulator=True,
)
EMU = tuple(parse_devices(fixture("adb_devices_l_emulator.txt")))


def by_name(facts: DoctorFacts) -> dict[str, object]:
    return {c.name: c for c in diagnose(facts)}


def healthy(**overrides: object) -> DoctorFacts:
    base: dict[str, object] = {
        "tools": TOOLS,
        "adb_version": (36, 0, 2),
        "devices": EMU,
        "device": DEVICE,
        "accel": (True, "WHPX is installed and usable."),
        "avds": ("aegis30", "aegis34"),
    }
    base.update(overrides)
    return DoctorFacts(**base)  # type: ignore[arg-type]


def blockers(facts: DoctorFacts) -> list[str]:
    return [c.name for c in diagnose(facts) if c.severity == "blocker" and not c.ok]


def test_healthy_environment_has_no_blockers() -> None:
    checks = diagnose(healthy())
    assert all(c.ok for c in checks), [c for c in checks if not c.ok]
    assert {c.name for c in checks} >= {
        "adb",
        "acceleration",
        "avds",
        "device",
        "api_level",
        "emulator_device",
    }


def test_missing_sdk_gives_setup_hint() -> None:
    [check] = diagnose(DoctorFacts(tools=SdkTools(None, None, None, (Path("C:/android-sdk"),))))
    assert check.name == "adb"
    assert not check.ok
    assert check.severity == "blocker"
    assert "ANDROID_HOME" in (check.fix_hint or "")
    assert "C:" in check.detail


def test_old_adb_and_missing_accel() -> None:
    facts = healthy(adb_version=(33, 0, 1), accel=(False, "WHPX is not installed or is not usable."))
    checks = {c.name: c for c in diagnose(facts)}
    assert not checks["adb"].ok
    assert "platform-tools" in (checks["adb"].fix_hint or "")
    assert not checks["acceleration"].ok
    assert "WHPX" in (checks["acceleration"].fix_hint or "")
    assert blockers(facts) == ["adb"]


def test_no_device_and_bad_states() -> None:
    facts = healthy(devices=(), device=None)
    assert blockers(facts) == ["device"]
    hint = next(c for c in diagnose(facts) if c.name == "device").fix_hint or ""
    assert "aegis34" in hint
    mixed = tuple(parse_devices(fixture("adb_devices_l_mixed.txt")))
    names = by_name(healthy(devices=mixed, device=None))
    assert "--device" in (names["device"].fix_hint or "")  # type: ignore[attr-defined]
    assert "USB" in (names["device:R58M40ABCDE"].fix_hint or "")  # type: ignore[attr-defined]
    assert not names["device:emulator-5556"].ok  # type: ignore[attr-defined]
    chosen = healthy(devices=mixed, selected_serial="emulator-5554")
    assert blockers(chosen) == []
    assert blockers(healthy(devices=mixed, selected_serial="nope")) == ["device"]
    assert blockers(healthy(devices=mixed, selected_serial="emulator-5556", device=None)) == ["device"]


def test_old_api_physical_device_missing_avds_and_guard() -> None:
    old = DEVICE.model_copy(update={"api_level": 29, "is_emulator": False})
    facts = healthy(
        device=old,
        avds=("aegis34",),
        unrestored_runs=(Path("reports/x"),),
        errors=("boom",),
        tools=SdkTools(TOOLS.sdk_root, TOOLS.adb, None, TOOLS.searched),
    )
    names = {c.name: c for c in diagnose(facts)}
    assert not names["api_level"].ok
    assert names["api_level"].severity == "warning"
    assert not names["emulator_device"].ok
    assert not names["emulator"].ok
    assert "avds" not in names  # emulator yoksa AVD listesi yok
    assert names["guard"].fix_hint == f"aegis doctor --restore {Path('reports/x')}"
    assert not names["probe"].ok
    assert blockers(facts) == ["guard"]
    missing_avd = {c.name: c for c in diagnose(healthy(avds=("aegis34",)))}
    assert "aegis30" in (missing_avd["avds"].fix_hint or "")


def test_sdk_search_order(tmp_path: Path) -> None:
    sdk = tmp_path / "sdk"
    adb_name = "adb.exe" if __import__("sys").platform == "win32" else "adb"
    (sdk / "platform-tools").mkdir(parents=True)
    (sdk / "platform-tools" / adb_name).write_bytes(b"")
    env = {"ANDROID_HOME": str(sdk), "HOME": str(tmp_path), "USERPROFILE": str(tmp_path), "PATH": ""}
    assert candidate_roots(env)[0] == sdk
    tools = find_sdk_tools(env)
    assert tools.sdk_root == sdk
    assert tools.emulator is None
    nothing = find_sdk_tools({"HOME": str(tmp_path), "USERPROFILE": str(tmp_path), "PATH": str(tmp_path)})
    assert nothing.adb is None or nothing.sdk_root is not None  # makinede C:\android-sdk olabilir


@pytest.mark.parametrize(("locale", "ok"), [("en-us", True), ("tr-tr", True), ("de-de", False), ("?", False)])
def test_device_language(locale: str, ok: bool) -> None:
    check = by_name(healthy(locale=locale))["locale"]
    assert check.ok is ok  # type: ignore[attr-defined]


@pytest.mark.parametrize(
    ("detail", "hint"),
    [
        ("This user doesn't have permissions to use KVM (/dev/kvm).", "usermod"),
        ("KVM is not installed on this machine (/dev/kvm is missing).", "modprobe"),
        ("Android Emulator hypervisor driver is not installed", "WHPX"),
    ],
)
def test_acceleration_hint_matches_the_problem(detail: str, hint: str) -> None:
    check = by_name(healthy(accel=(False, detail)))["acceleration"]
    assert hint in check.fix_hint  # type: ignore[attr-defined]
