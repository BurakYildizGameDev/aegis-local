"""A9 kabul ölçütleri (cihaz) — gerçek emülatörde kanıt: çökmeye ekran görüntüsü + stack trace + log
penceresi (uygulamanın kendi satırları), T07'de parola log kanıtında maskeli, HTML rapor çevrimdışı.

Gerçek `AndroidDriver` + orkestratör; AegisTarget 0.0.3+ gerekir.
"""

from __future__ import annotations

import json
import random
import time
from pathlib import Path

import pytest

from aegis.core.clock import SystemClock
from aegis.core.config import RunConfig, default_config_dir
from aegis.core.events import EventReader, EventWriter
from aegis.core.models import Action, ActionType, Locator, Platform, TargetSpec
from aegis.core.rundir import RunDir
from aegis.core.seeds import RunContext
from aegis.core.severity import load_severity_rules
from aegis.drivers.android.adb import AdbClient
from aegis.drivers.android.driver import AndroidDriver
from aegis.drivers.android.install import read_apk_meta
from aegis.engine.orchestrator import Orchestrator
from aegis.engine.strategies.unvisited_first import UnvisitedFirst
from aegis.oracles.canary_leak import CanaryLeakOracle
from aegis.oracles.crash import CrashOracle
from aegis.reporting.builder import build_report
from aegis.reporting.html_report import render_html

from .test_android_a6_device import AEGIS_APK, LOGIN_FLOW, PKG, on_main

pytestmark = pytest.mark.device
SECRET = "Aegis-2026"


def _locator(rid: str) -> Locator:
    return Locator(
        resource_id=rid, class_name="", structural_path="", bounds={"x1": 0, "y1": 0, "x2": 1, "y2": 1}
    )


def test_crash_and_password_log_get_real_evidence(adb: AdbClient, tmp_path: Path) -> None:
    if not AEGIS_APK.is_file():
        pytest.skip("AegisTarget derlenmemiş")
    config = RunConfig.model_validate(
        {
            "run": {"duration_s": 60},
            "platform": {"android": {"use_snapshot": False}},
            "setup_flows": LOGIN_FLOW,
        }
    )
    clock = SystemClock()
    driver = AndroidDriver(
        adb, config, clock, random.Random(0), tmp_path / "guard.json", "a9", apk_meta=read_apk_meta(AEGIS_APK)
    )
    with EventWriter(tmp_path / "events.jsonl", clock) as writer:
        orch = Orchestrator(
            driver=driver,
            oracles=[CrashOracle(), CanaryLeakOracle()],
            strategy=UnvisitedFirst(driver.capabilities(), config.explore),
            ctx=RunContext(9, clock),
            writer=writer,
            config=config,
            severity=load_severity_rules(default_config_dir() / "severity_rules.yaml"),
            target=TargetSpec(artifact_path=AEGIS_APK, platform=Platform.ANDROID),
            evidence_root=tmp_path,
        )
        try:
            orch._start()
            adb.shell("pm", "clear", PKG, check=False)
            adb.shell("pm", "grant", PKG, "android.permission.POST_NOTIFICATIONS", check=False)
            assert orch._preflight_setup_launch() is None  # setup flow: T07 parolayı loglar
            assert on_main(driver)
            orch._perform(
                Action(action_id="", type=ActionType.TAP, target=_locator("new_note"), origin="explorer"),
                orch._screen(),
            )
            orch._perform(
                Action(
                    action_id="",
                    type=ActionType.INPUT_TEXT,
                    target=_locator(f"{PKG}:id/note_title"),
                    payload="A" * 5001,
                    origin="fuzzer",
                ),
                orch._screen(),
            )
            orch._perform(
                Action(
                    action_id="",
                    type=ActionType.TAP,
                    target=_locator(f"{PKG}:id/save_button"),
                    params={"submit": True},
                    origin="fuzzer",
                ),
                orch._screen(),
            )
            deadline = time.monotonic() + 8.0  # log penceresi "+2 sn" dolsun
            while time.monotonic() < deadline:
                orch._drain(context=None)
                assert orch.evidence is not None
                orch.evidence.flush()
                time.sleep(0.5)
            orch._teardown("test")
        finally:
            driver.teardown()
    events = list(EventReader(tmp_path / "events.jsonl"))
    report = build_report(RunDir(tmp_path))
    by_rule = {f.rule_id: f for f in report.findings}
    crash = next(f for f in report.findings if f.rule_id == "STAB-CRASH-001" and "IllegalArgument" in f.title)
    kinds = {e.kind.value for e in crash.evidence}
    assert {"stacktrace", "screenshot", "log_excerpt"} <= kinds, kinds
    shot = next(e for e in crash.evidence if e.kind.value == "screenshot")
    assert (tmp_path / shot.path).read_bytes().startswith(b"\x89PNG")
    log = next(e for e in crash.evidence if e.kind.value == "log_excerpt")
    text = (tmp_path / log.path).read_text(encoding="utf-8")
    assert "AndroidRuntime" in text
    assert "title too long" in text
    assert "PRIV-LOG-001" in by_rule
    for ev in by_rule["PRIV-LOG-001"].evidence:
        body = (tmp_path / ev.path).read_bytes()
        assert SECRET.encode() not in body
    assert SECRET not in (tmp_path / "events.jsonl").read_text(encoding="utf-8")
    for path in (tmp_path / "evidence").rglob("*"):
        if path.is_file():
            assert SECRET.encode() not in path.read_bytes(), path
    assert any(e.kind == "evidence" for e in events)
    html = render_html(report, RunDir(tmp_path))
    assert "data:image/" in html
    assert "default-src 'none'" in html
    json.dumps(report.model_dump(mode="json"))
