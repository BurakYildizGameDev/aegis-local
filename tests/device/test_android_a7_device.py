"""A7 kabul ölçütleri (cihaz) — T07/T08 hedefli, negatif kontrol (şifreli prefs), T01 fuzz gönderimiyle.

Gerçek `AndroidDriver` + gerçek orkestratör parçaları; AegisTarget 0.0.3+ gerekir.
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
from aegis.core.events import EventReader, EventWriter
from aegis.core.models import Action, ActionType, Capability, Locator, Platform, TargetSpec
from aegis.core.seeds import RunContext
from aegis.core.severity import load_severity_rules
from aegis.drivers.android.adb import AdbClient
from aegis.drivers.android.driver import AndroidDriver
from aegis.drivers.android.install import read_apk_meta
from aegis.engine.orchestrator import Orchestrator
from aegis.engine.payloads import load_library
from aegis.engine.strategies.unvisited_first import UnvisitedFirst
from aegis.oracles.canary_leak import CanaryLeakOracle
from aegis.oracles.crash import CrashOracle
from aegis.oracles.input_length import InputLengthOracle
from aegis.oracles.storage_plaintext import StoragePlaintextOracle

from .test_android_a6_device import AEGIS_APK, LOGIN_FLOW, PKG, on_main

pytestmark = pytest.mark.device

ROOT = Path(__file__).resolve().parents[2]
LIBRARY = load_library(ROOT / "payloads" / "fuzz_payloads.yaml")
SECRET = "Aegis-2026"


def _locator(rid: str) -> Locator:
    return Locator(
        resource_id=rid, class_name="", structural_path="", bounds={"x1": 0, "y1": 0, "x2": 1, "y2": 1}
    )


@pytest.fixture
def build(adb: AdbClient, tmp_path: Path) -> Iterator[Any]:
    if not AEGIS_APK.is_file():
        pytest.skip("AegisTarget derlenmemiş")
    made: list[AndroidDriver] = []

    def make(flows: bool) -> tuple[Orchestrator, AndroidDriver, Path]:
        data: dict[str, Any] = {"run": {"duration_s": 60}, "platform": {"android": {"use_snapshot": False}}}
        if flows:
            data["setup_flows"] = LOGIN_FLOW
        config = RunConfig.model_validate(data)
        clock = SystemClock()
        driver = AndroidDriver(
            adb,
            config,
            clock,
            random.Random(0),
            tmp_path / f"guard{len(made)}.json",
            "a7",
            apk_meta=read_apk_meta(AEGIS_APK),  # debuggable → APP_STORAGE_READ (CLI de böyle verir)
        )
        made.append(driver)
        events = tmp_path / f"events{len(made)}.jsonl"
        writer = EventWriter(events, clock)
        writer.__enter__()
        orch = Orchestrator(
            driver=driver,
            oracles=[CrashOracle(), InputLengthOracle(), CanaryLeakOracle(), StoragePlaintextOracle()],
            strategy=UnvisitedFirst(driver.capabilities(), config.explore),
            ctx=RunContext(7, clock),
            writer=writer,
            config=config,
            severity=load_severity_rules(default_config_dir() / "severity_rules.yaml"),
            target=TargetSpec(artifact_path=AEGIS_APK, platform=Platform.ANDROID),
            payloads=LIBRARY,
        )
        orch._test_writer = writer  # type: ignore[attr-defined]
        return orch, driver, events

    try:
        yield make
    finally:
        for driver in made:
            driver.teardown()
            if driver.guard is not None:
                assert driver.guard.is_clean()


def _settle_logs(orch: Orchestrator, seconds: float = 3.0) -> None:
    """Logcat okuyucusu satırı birkaç yüz ms gecikmeyle verir; olayları toplar."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        orch._drain(context=None)
        time.sleep(0.5)


def _rules(orch: Orchestrator) -> dict[str, list[Any]]:
    out: dict[str, list[Any]] = {}
    for finding in orch.findings.findings:
        out.setdefault(finding.rule_id, []).append(finding)
    return out


def test_t07_t08_found_via_setup_flow_secret_and_encrypted_prefs_is_clean(build: Any, adb: AdbClient) -> None:
    orch, driver, events = build(True)
    assert Capability.APP_STORAGE_READ in driver.capabilities()
    orch._start()
    adb.shell("pm", "clear", PKG, check=False)
    assert orch._preflight_setup_launch() is None
    assert on_main(driver)
    _settle_logs(orch)
    orch._scan_storage("final")
    rules = _rules(orch)
    assert "PRIV-LOG-001" in rules, rules
    assert "PRIV-STORE-001" in rules, rules
    assert "PRIV-LOG-003" not in rules  # uiautomator2'nin "Setting text to" logu aracın kendisi
    store = rules["PRIV-STORE-001"][0]
    assert "login_draft.xml" in store.title
    assert "setup flow sırrı" in store.description
    scans = [e for e in EventReader(events) if e.kind == "storage_scan"]
    assert scans
    last = scans[-1].data["scan"]
    assert last["supported"]
    assert last["files_scanned"] >= 3  # session, login_draft, secure_prefs (+ varsa diğerleri)
    assert not any(
        "secure_prefs" in h["path"] for s in scans for h in s.data["scan"]["hits"]
    )  # negatif kontrol
    listing = adb.shell("run-as", PKG, "ls", "shared_prefs", check=False).stdout
    assert "secure_prefs.xml" in listing
    text = events.read_text(encoding="utf-8")
    assert SECRET not in text  # log satırı ve depolama alıntısı maskeli
    orch._test_writer.__exit__(None, None, None)  # type: ignore[attr-defined]


def test_t07_t08_found_via_fuzz_password_canary(build: Any, adb: AdbClient) -> None:
    orch, _, _ = build(False)
    orch._start()
    adb.shell("pm", "clear", PKG, check=False)
    assert orch._preflight_setup_launch() is None
    screen = orch._screen()
    assert any(e.locator.resource_id == f"{PKG}:id/login_button" for e in screen.elements)
    canary = orch.registry.issue("password", payload_id="canary.password")
    for rid, value, extra in (
        (f"{PKG}:id/email", "aegis@example.com", {}),
        (f"{PKG}:id/password", canary, {"canary": canary}),
    ):
        orch._perform(
            Action(
                action_id="",
                type=ActionType.INPUT_TEXT,
                target=_locator(rid),
                payload=value,
                params=extra,
                origin="fuzzer",
            ),
            orch._screen(),
        )
    orch._perform(
        Action(
            action_id="",
            type=ActionType.TAP,
            target=_locator(f"{PKG}:id/login_button"),
            params={"submit": True},
            origin="fuzzer",
        ),
        orch._screen(),
    )
    _settle_logs(orch)
    orch._scan_storage("after_submit")
    rules = _rules(orch)
    assert "PRIV-LOG-001" in rules, rules
    assert canary in rules["PRIV-LOG-001"][0].description
    assert "PRIV-STORE-001" in rules, rules
    assert "login_draft.xml (pwd)" in rules["PRIV-STORE-001"][0].description
    orch._test_writer.__exit__(None, None, None)  # type: ignore[attr-defined]


def test_t01_found_by_fuzz_submit_and_input_length(build: Any, adb: AdbClient) -> None:
    orch, _, _ = build(True)
    orch._start()
    adb.shell("pm", "clear", PKG, check=False)
    assert orch._preflight_setup_launch() is None
    orch._perform(
        Action(action_id="", type=ActionType.TAP, target=_locator("new_note"), origin="explorer"),
        orch._screen(),
    )
    long_title = Action(
        action_id="",
        type=ActionType.INPUT_TEXT,
        target=_locator(f"{PKG}:id/note_title"),
        payload="A" * 10_000,
        payload_id="len.10000",
        origin="fuzzer",
    )
    result = orch._perform(long_title, orch._screen())
    assert result.ok, result
    assert "INP-LEN-001" in _rules(orch)  # maxLength 20000: 10.000 karakter kesilmeden kabul edildi
    assert "STAB-CRASH-001" not in _rules(orch)  # yalnızca girmek çökertmez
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
    _settle_logs(orch, 5.0)
    crashes = _rules(orch).get("STAB-CRASH-001", [])
    assert any("IllegalArgumentException" in f.title for f in crashes), _rules(orch)
    orch._test_writer.__exit__(None, None, None)  # type: ignore[attr-defined]
