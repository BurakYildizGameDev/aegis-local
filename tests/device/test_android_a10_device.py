"""A10 cihaz ölçütü — gerçek emülatörde replay: T01 (5001 karakterlik başlık + Kaydet) kısa bir zincirle
tetiklenir, koşunun olay günlüğünden betik çıkarılır ve `clear_data` + giriş flow'undan sonra replay
çökmeyi aynı parmak iziyle yeniden üretir. Başlık kütüphanedeki 5001 karakterlik payload'dır: olay
günlüğünde kısaltılır, replay onu `payload_id` + tohumdan yeniden üretir."""

from __future__ import annotations

import random
from pathlib import Path

import pytest

from aegis.core.clock import SystemClock
from aegis.core.config import RunConfig, default_config_dir
from aegis.core.events import EventWriter
from aegis.core.models import Action, ActionType, Locator, Platform, TargetSpec
from aegis.core.seeds import RunContext
from aegis.core.severity import load_severity_rules
from aegis.drivers.android.adb import AdbClient
from aegis.drivers.android.driver import AndroidDriver
from aegis.drivers.android.install import read_apk_meta
from aegis.engine.orchestrator import Orchestrator
from aegis.engine.payloads import generate, load_library
from aegis.engine.replay import ReplayPlan, load_script
from aegis.engine.state_machine import RunState
from aegis.engine.strategies.random_walk import RandomWalk
from aegis.oracles.crash import CrashOracle

from .test_android_a6_device import AEGIS_APK, LOGIN_FLOW, PKG, on_main

pytestmark = pytest.mark.device
REPO = Path(__file__).resolve().parents[2]
LIBRARY = load_library(REPO / "payloads" / "fuzz_payloads.yaml")
SEED = 10


def _locator(rid: str) -> Locator:
    return Locator(
        resource_id=rid, class_name="", structural_path="", bounds={"x1": 0, "y1": 0, "x2": 1, "y2": 1}
    )


def _orchestrator(
    adb: AdbClient, root: Path, writer: EventWriter, replay: ReplayPlan | None = None
) -> Orchestrator:
    config = RunConfig.model_validate(
        {
            "run": {"duration_s": 60},
            "platform": {"android": {"use_snapshot": False}},
            "setup_flows": LOGIN_FLOW,
        }
    )
    clock = writer._clock
    driver = AndroidDriver(
        adb,
        config,
        clock,
        random.Random(0),
        root / "guard.json",
        root.name,
        apk_meta=read_apk_meta(AEGIS_APK),
    )
    return Orchestrator(
        driver=driver,
        oracles=[CrashOracle()],
        strategy=RandomWalk(driver.capabilities()),
        ctx=RunContext(SEED, clock),
        writer=writer,
        config=config,
        severity=load_severity_rules(default_config_dir() / "severity_rules.yaml"),
        target=TargetSpec(artifact_path=AEGIS_APK, platform=Platform.ANDROID),
        payloads=LIBRARY,
        replay=replay,
    )


def _long_title_payload() -> tuple[str, str]:
    spec = next(
        s for s in LIBRARY.ui_candidates("free_text", ["boundary"]) if int(s.params.get("count", 0)) == 5001
    )
    return spec.id, generate(spec, SEED).value


@pytest.mark.timeout(300)
def test_replay_reproduces_t01_on_device(adb: AdbClient, tmp_path: Path) -> None:
    if not AEGIS_APK.is_file():
        pytest.skip("AegisTarget derlenmemiş")
    original = tmp_path / "orig"
    original.mkdir()
    payload_id, value = _long_title_payload()
    with EventWriter(original / "events.jsonl", SystemClock()) as writer:
        orch = _orchestrator(adb, original, writer)
        try:
            orch._start()
            adb.shell("pm", "clear", PKG, check=False)
            adb.shell("pm", "grant", PKG, "android.permission.POST_NOTIFICATIONS", check=False)
            assert orch._preflight_setup_launch() is None
            assert on_main(orch.driver)  # type: ignore[arg-type]
            orch._go(RunState.EXPLORE)
            for planned in (
                Action(action_id="", type=ActionType.TAP, target=_locator("new_note"), origin="explorer"),
                Action(
                    action_id="",
                    type=ActionType.INPUT_TEXT,
                    target=_locator(f"{PKG}:id/note_title"),
                    payload=value,
                    payload_id=payload_id,
                    origin="fuzzer",
                ),
                Action(
                    action_id="",
                    type=ActionType.TAP,
                    target=_locator(f"{PKG}:id/save_button"),
                    params={"submit": True},
                    origin="fuzzer",
                ),
            ):
                orch._perform(planned, orch._screen())
            orch._teardown("test")
            orch._finish("test")
        finally:
            orch.driver.teardown()
    crash = next((f for f in orch.findings.findings if "IllegalArgument" in f.title), None)
    assert crash is not None, [f.title for f in orch.findings.findings]
    script = load_script(original, crash.finding_id, payloads=LIBRARY)
    assert [s.action.type for s in script.steps] == [ActionType.TAP, ActionType.INPUT_TEXT, ActionType.TAP]
    assert script.steps[1].action.payload == value  # kısaltılmış kayıttan yeniden üretildi

    replay_dir = tmp_path / "replay"
    replay_dir.mkdir()
    with EventWriter(replay_dir / "events.jsonl", SystemClock()) as writer:
        result = _orchestrator(adb, replay_dir, writer, ReplayPlan(script=script, run_id="orig")).run()
    assert result.reason == "replay_reproduced", result.replay
    assert result.replay is not None
    assert result.replay["performed"] == 3
