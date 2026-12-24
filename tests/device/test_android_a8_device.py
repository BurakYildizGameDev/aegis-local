"""A8 kabul ölçütleri (cihaz) — süreç ölümü + son görevden geri yükleme (T16), işlem sırasında döndürme
(T03), `am kill`'in yalnızca arka planda çağrılması, rapid tap / art arda BACK / bellek baskısı.

Gerçek `AndroidDriver` + orkestratör parçaları; AegisTarget 0.0.4+ gerekir.
"""

from __future__ import annotations

import random
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from aegis.core.clock import SystemClock
from aegis.core.config import RunConfig, default_config_dir
from aegis.core.events import EventWriter
from aegis.core.models import Action, ActionType, Capability, Locator, Platform, TargetSpec
from aegis.core.seeds import RunContext
from aegis.core.severity import load_severity_rules
from aegis.drivers.android.adb import AdbClient
from aegis.drivers.android.driver import AndroidDriver
from aegis.drivers.android.install import read_apk_meta
from aegis.engine.orchestrator import Orchestrator
from aegis.engine.strategies.unvisited_first import UnvisitedFirst
from aegis.oracles.crash import CrashOracle
from aegis.oracles.process_death import ProcessDeathOracle

from .test_android_a6_device import AEGIS_APK, LOGIN_FLOW, PKG, on_main

pytestmark = pytest.mark.device


def _locator(rid: str) -> Locator:
    return Locator(
        resource_id=rid, class_name="", structural_path="", bounds={"x1": 0, "y1": 0, "x2": 1, "y2": 1}
    )


@pytest.fixture
def orch(adb: AdbClient, tmp_path: Path) -> Iterator[Orchestrator]:
    if not AEGIS_APK.is_file():
        pytest.skip("AegisTarget derlenmemiş")
    meta = read_apk_meta(AEGIS_APK)
    if int(meta.version_code or 0) < 4:
        pytest.skip("AegisTarget 0.0.4+ (T16) gerekir")
    config = RunConfig.model_validate(
        {
            "run": {"duration_s": 60},
            "platform": {"android": {"use_snapshot": False}},
            "setup_flows": LOGIN_FLOW,
        }
    )
    clock = SystemClock()
    driver = AndroidDriver(adb, config, clock, random.Random(0), tmp_path / "guard.json", "a8", apk_meta=meta)
    with EventWriter(tmp_path / "events.jsonl", clock) as writer:
        orchestrator = Orchestrator(
            driver=driver,
            oracles=[CrashOracle(), ProcessDeathOracle()],
            strategy=UnvisitedFirst(driver.capabilities(), config.explore),
            ctx=RunContext(8, clock),
            writer=writer,
            config=config,
            severity=load_severity_rules(default_config_dir() / "severity_rules.yaml"),
            target=TargetSpec(artifact_path=AEGIS_APK, platform=Platform.ANDROID),
        )
        orchestrator._start()
        adb.shell("pm", "clear", PKG, check=False)
        adb.shell("pm", "grant", PKG, "android.permission.POST_NOTIFICATIONS", check=False)
        assert orchestrator._preflight_setup_launch() is None
        assert on_main(driver)
        try:
            yield orchestrator
        finally:
            driver.teardown()
            if driver.guard is not None:
                assert driver.guard.is_clean()


def _do(orch: Orchestrator, kind: ActionType, rid: str | None = None, **params: Any) -> Any:
    action = Action(
        action_id="",
        type=kind,
        target=_locator(rid) if rid else None,
        params=params,
        origin="stress",
    )
    return orch._perform(action, orch._screen())


def _settle(orch: Orchestrator, seconds: float = 4.0) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        orch._drain(context=None)
        time.sleep(0.5)


def _rules(orch: Orchestrator) -> dict[str, list[Any]]:
    out: dict[str, list[Any]] = {}
    for finding in orch.findings.findings:
        out.setdefault(finding.rule_id, []).append(finding)
    return out


def _pids(adb: AdbClient) -> str:
    return str(adb.shell("pidof", PKG, check=False).stdout).strip()


def test_t16_process_death_restore_via_recents(orch: Orchestrator, adb: AdbClient) -> None:
    caps = orch.driver.capabilities()
    assert {Capability.PROCESS_KILL, Capability.MEMORY_PRESSURE} <= caps
    _do(orch, ActionType.TAP, "new_note")
    screen = orch._screen()
    assert any(e.locator.resource_id == f"{PKG}:id/note_title" for e in screen.elements)
    steps = orch.stress._process_death(screen)
    assert [s.action.type for s in steps] == [
        ActionType.INPUT_TEXT,
        ActionType.BACKGROUND,
        ActionType.SYSTEM,
        ActionType.FOREGROUND,
    ]
    results = [orch._perform(step.action, orch._screen()) for step in steps]
    assert all(r.ok for r in results), [(r.error_code, r.error_detail) for r in results]
    killed, restored = results[2].achieved, results[3].achieved
    assert killed["killed"] is True
    assert killed["foreground"] != PKG  # öldürme anında hedef önde değildi
    assert restored["method"] == "recents"
    assert restored["process_started"] is True
    assert restored["component"].endswith(".MainActivity")  # başlatıcı (LoginActivity) değil: geri yükleme
    _settle(orch)
    rules = _rules(orch)
    crashes = [f.title for f in rules.get("STAB-CRASH-001", [])]
    assert any("UninitializedPropertyAccessException" in t for t in crashes), rules
    assert "STAB-DEATH-001" not in rules  # aracın kendi öldürmesi bulgu değil


def test_kill_is_refused_while_target_in_foreground(orch: Orchestrator, adb: AdbClient) -> None:
    before = _pids(adb)
    assert before
    refused = _do(orch, ActionType.SYSTEM, command="kill_background")
    assert not refused.ok
    assert refused.error_code == "TARGET_IN_FOREGROUND"
    assert _pids(adb) == before
    trimmed = _do(orch, ActionType.SYSTEM, command="trim_memory", level="RUNNING_CRITICAL")
    assert trimmed.ok, trimmed.error_detail
    assert _pids(adb) == before


def test_t03_rotate_during_save_and_measured_timings(orch: Orchestrator, adb: AdbClient) -> None:
    rapid = _do(orch, ActionType.RAPID_TAP, "settings_button", count=10, interval_ms=50)
    assert rapid.ok
    assert len(rapid.achieved["intervals_ms"]) == 9
    shell = int(adb.getprop("ro.build.version.sdk")) >= 31
    assert rapid.achieved["method"] == ("device_shell" if shell else "u2_loop")
    backs = _do(orch, ActionType.BACK, count=3, interval_ms=150)
    assert backs.ok
    assert len(backs.achieved["intervals_ms"]) == 2
    assert backs.achieved["method"] == rapid.achieved["method"]
    if not on_main(orch.driver):  # ayarlar açıldıysa geri dönülmüş olmalı; değilse uygulamayı aç
        orch.driver.launch()
    _do(orch, ActionType.TAP, "new_note")
    tapped = _do(orch, ActionType.TAP, f"{PKG}:id/save_button", submit=True, rotate_after_ms=200)
    assert tapped.ok, tapped.error_detail
    assert 200 <= tapped.achieved["rotate_after_ms"] < 900
    _do(orch, ActionType.ROTATE, orientation="natural")
    _settle(orch)
    crashes = [f.title for f in _rules(orch).get("STAB-CRASH-001", [])]
    assert any("IllegalStateException" in t for t in crashes), crashes


def test_launch_finds_the_launcher_the_app_switched_to(orch: Orchestrator) -> None:
    """Manifest'teki başlatıcı artık yok (uygulama simgesini değiştirdi): etkin olan sistemden sorulur."""
    driver = orch.driver
    assert isinstance(driver, AndroidDriver)
    assert driver.performer is not None
    real = driver.performer.app.launcher
    driver.performer.app.launcher = f"{PKG}.SwitchedOffActivity"
    result = driver.performer.launch()
    assert result["achieved"]["total_time_ms"] is not None
    found = driver.performer.app.launcher
    assert found is not None
    assert real is not None
    assert found.rsplit(".", 1)[-1] == real.rsplit(".", 1)[-1]
