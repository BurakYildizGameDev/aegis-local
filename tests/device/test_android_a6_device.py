"""A6 kabul ölçütleri (cihaz) — setup flow ile giriş, CLEAR_DATA sonrası otomatik yeniden giriş,
snapshot sıfırlama ve yeniden bağlanma; gerçek `AndroidDriver` + gerçek orkestratör parçalarıyla.
"""

from __future__ import annotations

import os
import random
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from aegis.core.clock import SystemClock
from aegis.core.config import RunConfig
from aegis.core.events import EventReader, EventWriter, RunEvent
from aegis.core.models import Capability, Platform, ResetLevel, TargetSpec
from aegis.core.seeds import RunContext
from aegis.core.severity import SeverityRules
from aegis.drivers.android.adb import AdbClient
from aegis.drivers.android.driver import AndroidDriver
from aegis.drivers.android.emulator import snapshot_delete, snapshot_list
from aegis.engine.orchestrator import Orchestrator
from aegis.engine.strategies.unvisited_first import UnvisitedFirst

pytestmark = pytest.mark.device

ROOT = Path(__file__).resolve().parents[2]
AEGIS_APK = ROOT / "test-targets/android/AegisTarget/app/build/outputs/apk/debug/app-debug.apk"
PKG = "com.aegis.target"
LOGIN_FLOW: dict[str, Any] = {
    "login": {
        "when": ["after_launch", "after_clear_data", "after_reinstall", "after_snapshot"],
        "only_if": {"element": {"resource_id": f"{PKG}:id/login_button"}},
        "steps": [
            {
                "action": "input_text",
                "locator": {"resource_id": f"{PKG}:id/email"},
                "value": "demo@aegis.test",
            },
            {
                "action": "input_text",
                "locator": {"resource_id": f"{PKG}:id/password"},
                "value": "Aegis-2026",
                "secret": True,
            },
            {"action": "tap", "locator": {"resource_id": f"{PKG}:id/login_button"}},
            {"expect": {"element": {"resource_id": "new_note"}, "timeout_s": 15}},
        ],
    }
}


def make_config(**android: Any) -> RunConfig:
    return RunConfig.model_validate(
        {"run": {"duration_s": 60}, "setup_flows": LOGIN_FLOW, "platform": {"android": android}}
    )


@pytest.fixture
def orchestrated(adb: AdbClient, tmp_path: Path) -> Iterator[tuple[Orchestrator, AndroidDriver, Path]]:
    if not AEGIS_APK.is_file():
        pytest.skip("AegisTarget derlenmemiş")
    config = make_config(use_snapshot=False)
    clock = SystemClock()
    driver = AndroidDriver(adb, config, clock, random.Random(0), tmp_path / "guard.json", "a6")
    events = tmp_path / "events.jsonl"
    with EventWriter(events, clock) as writer:
        orch = Orchestrator(
            driver=driver,
            oracles=[],
            strategy=UnvisitedFirst(driver.capabilities(), config.explore),
            ctx=RunContext(1, clock),
            writer=writer,
            config=config,
            severity=SeverityRules({}),
            target=TargetSpec(artifact_path=AEGIS_APK, platform=Platform.ANDROID),
        )
        try:
            yield orch, driver, events
        finally:
            driver.teardown()
    assert driver.guard is not None
    assert driver.guard.is_clean()


def flow_events(path: Path) -> list[RunEvent]:
    return [
        e
        for e in EventReader(path)
        if e.kind == "technical" and str(e.data.get("name", "")).startswith("setup_flow")
    ]


def on_main(driver: AndroidDriver) -> bool:
    return any(e.locator.resource_id == "new_note" for e in driver.get_screen().elements)


def test_setup_flow_logs_in_and_relogs_after_clear_data(
    orchestrated: tuple[Orchestrator, AndroidDriver, Path], adb: AdbClient
) -> None:
    orch, driver, events = orchestrated
    orch._start()
    adb.shell("pm", "clear", PKG, check=False)  # önceki testlerden kalan oturum olmasın
    assert orch._preflight_setup_launch() is None
    assert on_main(driver), "setup flow girişi yapmadı"
    started = time.monotonic()
    crashes = orch._reset(ResetLevel.CLEAR_DATA)  # oturum silinir → after_clear_data akışı
    elapsed = time.monotonic() - started
    assert crashes == []
    assert on_main(driver), "CLEAR_DATA sonrası otomatik yeniden giriş olmadı"
    names = [e.data["name"] for e in flow_events(events)]
    assert names == ["setup_flow_done", "setup_flow_done"]
    # izinler geri verildi: bildirim izni diyaloğu çıkmadı (API 33+)
    granted = adb.shell("dumpsys", "package", PKG, check=False).stdout
    if driver.device_info().api_level and driver.device_info().api_level >= 33:  # type: ignore[operator]
        assert "POST_NOTIFICATIONS: granted=true" in granted
    orch._reset(ResetLevel.RESTART)  # oturum hatırlanır → only_if akışı atlar
    assert on_main(driver)
    assert [e.data["name"] for e in flow_events(events)][-1] == "setup_flow_skipped"
    text = events.read_text(encoding="utf-8")
    assert "Aegis-2026" not in text  # secret: true
    print(f"CLEAR_DATA + yeniden giriş: {elapsed:.1f} sn")


def test_reconnect_recovers_uiautomator(orchestrated: tuple[Orchestrator, AndroidDriver, Path]) -> None:
    orch, driver, _ = orchestrated
    orch._start()
    orch._preflight_setup_launch()
    assert driver.reconnect() is True
    assert driver.get_screen().is_target_app


@pytest.mark.skipif(
    os.environ.get("AEGIS_SNAPSHOT_TEST") != "1",
    reason="snapshot yükleme WHPX'te emülatörü bozabiliyor (ADR 0020); AEGIS_SNAPSHOT_TEST=1 ile çalıştırın",
)
def test_snapshot_reset_restores_clean_state(adb: AdbClient, tmp_path: Path) -> None:
    if not AEGIS_APK.is_file():
        pytest.skip("AegisTarget derlenmemiş")
    if not adb.serial or not adb.serial.startswith("emulator-"):
        pytest.skip("snapshot yalnızca emülatörde")
    config = make_config(use_snapshot=True)
    clock = SystemClock()
    driver = AndroidDriver(adb, config, clock, random.Random(0), tmp_path / "guard.json", "a6s")
    adb.shell("pm", "clear", PKG, check=False)
    name: str | None = None
    try:
        started = time.monotonic()
        driver.setup(TargetSpec(artifact_path=AEGIS_APK, platform=Platform.ANDROID), None)
        save_s = time.monotonic() - started
        name = driver._snapshot
        assert name is not None, driver.drain_notices()
        assert Capability.RESET_SNAPSHOT in driver.capabilities()
        driver.launch()
        adb.shell("am", "force-stop", PKG)
        # oturum açıkmış gibi veri yaz (snapshot'tan SONRA): snapshot'a dönünce kaybolmalı
        driver.reset_app_state(ResetLevel.RESTART)
        started = time.monotonic()
        driver.reset_app_state(ResetLevel.SNAPSHOT)
        load_s = time.monotonic() - started
        screen = driver.get_screen()
        assert screen.is_target_app
        assert any(e.locator.resource_id == f"{PKG}:id/login_button" for e in screen.elements)
        assert driver.drain_events() == []  # araç kaynaklı: ölüm bulgusu yok
        print(f"snapshot kaydet+kurulum {save_s:.1f} sn, snapshot'a dönüş+başlatma {load_s:.1f} sn")
    finally:
        driver.teardown()
        if name is not None and name in snapshot_list(adb):
            snapshot_delete(adb, name)  # geliştirme AVD'sini kirletme (~RAM boyutunda dosya)
    assert driver.guard is not None
    assert driver.guard.is_clean()
