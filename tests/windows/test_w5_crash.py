from __future__ import annotations

import json
import os
import random
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

import pytest

from aegis.cli.commands.run import default_oracles, write_run_manifest
from aegis.cli.output import write_reports
from aegis.core.clock import SystemClock
from aegis.core.config import ExploreSection, RunConfig, RunSection, default_config_dir
from aegis.core.events import EventWriter
from aegis.core.models import (
    Action,
    ActionType,
    DeviceEvent,
    DeviceEventType,
    ElementType,
    Platform,
    ScreenState,
    TargetSpec,
    UIElement,
)
from aegis.core.rundir import create_run_dir
from aegis.core.seeds import RunContext
from aegis.core.severity import load_severity_rules
from aegis.drivers.windows.driver import WindowsDriver
from aegis.engine.orchestrator import Orchestrator
from aegis.engine.strategies.base import BudgetView, ExplorationStrategy, ScreenGraphView
from aegis.reporting.builder import build_report

pytestmark = [pytest.mark.windows, pytest.mark.skipif(sys.platform != "win32", reason="yalnızca Windows")]


@pytest.fixture
def fixed_target_dir() -> Path:
    value = os.environ.get("AEGIS_WIN_TARGET_FIXED")
    if not value or not Path(value).is_dir():
        pytest.skip("AEGIS_WIN_TARGET_FIXED taşınabilir uygulama klasörü gerekli")
    return Path(value)


@pytest.fixture
def native_target_dir() -> Path:
    value = os.environ.get("AEGIS_WIN_NATIVE")
    if not value or not Path(value).is_dir():
        pytest.skip("AEGIS_WIN_NATIVE derleme klasörü gerekli")
    return Path(value)


def _launch(artifact: Path, tmp_path: Path, app_id: str | None = "AegisTargetWin.exe") -> WindowsDriver:
    driver = WindowsDriver(RunConfig(), SystemClock(), tmp_path, allow_unisolated=True)
    driver.setup(TargetSpec(artifact_path=artifact, platform=Platform.WINDOWS, app_id=app_id), None)
    driver.launch()
    return driver


def _wait_window(driver: WindowsDriver, name: str, timeout_s: float = 15.0) -> ScreenState:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        screen = driver.get_screen()
        if screen.is_target_app and screen.window_name == name:
            return screen
        time.sleep(0.2)
    raise AssertionError(f"{name} penceresi {timeout_s:.0f} sn içinde açılmadı")


def _find_el(screen: ScreenState, resource_id: str) -> UIElement:
    found = next((e for e in screen.elements if e.locator.resource_id == resource_id), None)
    if found is None:
        dump = [(e.locator.resource_id, e.content_desc, e.text) for e in screen.elements]
        raise AssertionError(f"{resource_id!r} öğesi bulunamadı: {dump}")
    return found


def _tap(driver: WindowsDriver, screen: ScreenState, resource_id: str) -> None:
    el = _find_el(screen, resource_id)
    res = driver.perform(
        Action(action_id=f"tap-{resource_id}", type=ActionType.TAP, target=el.locator, origin="explorer")
    )
    assert res.ok, res


def _input_text(driver: WindowsDriver, screen: ScreenState, resource_id: str, value: str) -> None:
    el = _find_el(screen, resource_id)
    res = driver.perform(
        Action(
            action_id=f"input-{resource_id}",
            type=ActionType.INPUT_TEXT,
            target=el.locator,
            payload=value,
            origin="explorer",
        )
    )
    assert res.ok, res


def _login(driver: WindowsDriver) -> ScreenState:
    deadline = time.monotonic() + 15.0
    screen: ScreenState | None = None
    while time.monotonic() < deadline:
        screen = driver.get_screen()
        if screen.is_target_app and screen.window_name in {"loginForm", "mainForm"}:
            break
        time.sleep(0.2)
    assert screen is not None
    assert screen.is_target_app
    if screen.window_name == "mainForm":
        return screen
    _input_text(driver, screen, "emailBox", "demo@aegis.test")
    screen = driver.get_screen()
    _input_text(driver, screen, "passwordBox", "Aegis-2026")
    screen = driver.get_screen()
    _tap(driver, screen, "loginButton")
    return _wait_window(driver, "mainForm")


def _poll_events(
    driver: WindowsDriver,
    wanted: set[DeviceEventType],
    timeout_s: float = 15.0,
) -> list[DeviceEvent]:
    collected: list[DeviceEvent] = []
    seen_types: set[DeviceEventType] = set()
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        batch = driver.drain_events()
        if batch:
            collected.extend(batch)
            seen_types.update(ev.type for ev in batch)
            if wanted <= seen_types:
                return collected
        time.sleep(0.25)
    raise AssertionError(f"Beklenen olaylar gelmedi: eksik={sorted(wanted - seen_types)}, gelen={collected}")


def _dismiss_dialog(driver: WindowsDriver, expected_window: str, timeout_s: float = 10.0) -> ScreenState:
    time.sleep(0.3)
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        screen = driver.get_screen()
        if screen.is_target_app and screen.window_name == expected_window:
            return screen
        ok_btn = next(
            (
                e
                for e in screen.elements
                if e.element_type is ElementType.BUTTON
                and (e.content_desc or e.text or "").strip().casefold() in {"tamam", "ok"}
            ),
            None,
        )
        if ok_btn is not None:
            driver.perform(
                Action(action_id="ok-btn", type=ActionType.TAP, target=ok_btn.locator, origin="explorer")
            )
        else:
            driver.perform(
                Action(action_id="ok-key", type=ActionType.KEY, params={"key": "enter"}, origin="explorer")
            )
        time.sleep(0.3)
    return _wait_window(driver, expected_window, timeout_s=3.0)


def test_wt01_managed_crash_long_title(target_dir: Path, tmp_path: Path) -> None:
    driver = _launch(target_dir, tmp_path)
    try:
        main = _login(driver)
        _tap(driver, main, "newNoteButton")
        editor = _wait_window(driver, "editorForm")
        _input_text(driver, editor, "titleBox", "A" * 5001)
        editor = driver.get_screen()
        _tap(driver, editor, "saveButton")

        events = _poll_events(driver, {DeviceEventType.EXIT_INFO, DeviceEventType.CRASH_MANAGED})
        exit_ev = next(ev for ev in events if ev.type is DeviceEventType.EXIT_INFO)
        crash_ev = next(ev for ev in events if ev.type is DeviceEventType.CRASH_MANAGED)
        assert exit_ev.metadata["exit_code_hex"] == "0xE0434352"
        assert crash_ev.metadata["exit_code_hex"] == "0xE0434352"
        assert "title too long" in crash_ev.raw.lower(), crash_ev.raw
    finally:
        driver.teardown()


def test_wt02_native_crash_boom(target_dir: Path, tmp_path: Path) -> None:
    driver = _launch(target_dir, tmp_path)
    try:
        main = _login(driver)
        _tap(driver, main, "nativeButton")
        native_form = _wait_window(driver, "nativeForm")
        _input_text(driver, native_form, "nativeInput", "boom")
        native_form = driver.get_screen()
        _tap(driver, native_form, "nativeRunButton")

        events = _poll_events(driver, {DeviceEventType.EXIT_INFO, DeviceEventType.CRASH_NATIVE})
        exit_ev = next(ev for ev in events if ev.type is DeviceEventType.EXIT_INFO)
        crash_ev = next(ev for ev in events if ev.type is DeviceEventType.CRASH_NATIVE)
        assert exit_ev.metadata["exit_code_hex"] == "0xC0000005"
        assert crash_ev.metadata["exit_code_hex"] == "0xC0000005"
        assert "0xC0000005" in crash_ev.raw
        assert "0xC0000005" in crash_ev.summary
    finally:
        driver.teardown()


def test_wt03_hang_anr(target_dir: Path, tmp_path: Path) -> None:
    driver = _launch(target_dir, tmp_path)
    try:
        main = _login(driver)
        driver.drain_events()
        _tap(driver, main, "heavyButton")
        time.sleep(0.5)

        anrs: list[DeviceEvent] = []
        deadline = time.monotonic() + 12.0
        while time.monotonic() < deadline:
            batch = [ev for ev in driver.drain_events() if ev.type is DeviceEventType.ANR]
            if batch:
                anrs.extend(batch)
                break
            time.sleep(0.5)
        assert len(anrs) == 1
        assert float(anrs[0].metadata["duration_s"]) >= 5.0

        again = [ev for ev in driver.drain_events() if ev.type is DeviceEventType.ANR]
        assert again == []
    finally:
        driver.teardown()


def test_fixed_build_produces_no_crash_or_anr(fixed_target_dir: Path, tmp_path: Path) -> None:
    driver = _launch(fixed_target_dir, tmp_path)
    try:
        main = _login(driver)
        driver.drain_events()

        # WT01 (fixed): modal uyarı sonrası editörü kapat.
        _tap(driver, main, "newNoteButton")
        editor = _wait_window(driver, "editorForm")
        _input_text(driver, editor, "titleBox", "A" * 5001)
        editor = driver.get_screen()
        _tap(driver, editor, "saveButton")
        editor = _dismiss_dialog(driver, "editorForm")
        _tap(driver, editor, "cancelButton")
        main = _wait_window(driver, "mainForm")

        # WT02 (fixed): native ekranda boom girdisi uyarı gösterir, çökmez.
        _tap(driver, main, "nativeButton")
        native_form = _wait_window(driver, "nativeForm")
        _input_text(driver, native_form, "nativeInput", "boom")
        native_form = driver.get_screen()
        _tap(driver, native_form, "nativeRunButton")
        _dismiss_dialog(driver, "nativeForm")
        driver.perform(Action(action_id="close-native", type=ActionType.BACK, origin="explorer"))
        main = _wait_window(driver, "mainForm")

        # WT03 (fixed): anında MessageBox döner, donmaz.
        _tap(driver, main, "heavyButton")
        _dismiss_dialog(driver, "mainForm")

        events = driver.drain_events()
        bad_types = {
            DeviceEventType.CRASH_MANAGED,
            DeviceEventType.CRASH_NATIVE,
            DeviceEventType.ANR,
            DeviceEventType.PROCESS_DIED,
        }
        assert [ev for ev in events if ev.type in bad_types] == []
        assert driver.collect_telemetry().process_alive
    finally:
        driver.teardown()


def test_wn01_native_target_crash(native_target_dir: Path, tmp_path: Path) -> None:
    driver = _launch(native_target_dir, tmp_path, app_id="AegisTargetNative.exe")
    try:
        deadline = time.monotonic() + 15.0
        screen: ScreenState | None = None
        while time.monotonic() < deadline:
            current = driver.get_screen()
            if current.is_target_app and current.elements:
                screen = current
                break
            time.sleep(0.2)
        assert screen is not None
        assert screen.is_target_app

        edit = next(
            (e for e in screen.elements if e.locator.resource_id == "101"),
            next((e for e in screen.elements if e.element_type is ElementType.INPUT), None),
        )
        assert edit is not None, screen.elements
        input_res = driver.perform(
            Action(
                action_id="native-input",
                type=ActionType.INPUT_TEXT,
                target=edit.locator,
                payload="A" * 100,
                origin="explorer",
            )
        )
        assert input_res.ok, input_res

        screen = driver.get_screen()
        btn = next(
            (e for e in screen.elements if e.locator.resource_id == "103"),
            next(
                (
                    e
                    for e in screen.elements
                    if e.element_type is ElementType.BUTTON
                    and "tampon" in (e.content_desc or e.text or "").casefold()
                ),
                None,
            ),
        )
        assert btn is not None, screen.elements
        tap_res = driver.perform(
            Action(action_id="native-buffer", type=ActionType.TAP, target=btn.locator, origin="explorer")
        )
        assert tap_res.ok, tap_res

        events = _poll_events(driver, {DeviceEventType.EXIT_INFO, DeviceEventType.CRASH_NATIVE})
        exit_ev = next(ev for ev in events if ev.type is DeviceEventType.EXIT_INFO)
        crash_ev = next(ev for ev in events if ev.type is DeviceEventType.CRASH_NATIVE)
        assert exit_ev.metadata["exit_code_hex"] == "0xC0000409"
        assert crash_ev.metadata["exit_code_hex"] == "0xC0000409"
    finally:
        driver.teardown()


class _Wt01TwiceStrategy(ExplorationStrategy):
    name = "wt01_twice"

    def __init__(self) -> None:
        self.orchestrator: Orchestrator | None = None
        self._filled_email = False
        self._filled_password = False
        self._filled_title = False
        self._seq = 0

    def _next_id(self) -> str:
        self._seq += 1
        return f"wt01_{self._seq}"

    def next_action(
        self, screen: ScreenState, graph: ScreenGraphView, rng: random.Random, budget: BudgetView
    ) -> Action | None:
        if self.orchestrator is not None:
            managed_hits = sum(
                f.occurrences for f in self.orchestrator.findings.findings if f.rule_id == "STAB-CRASH-001"
            )
            if managed_hits >= 2:
                self.orchestrator.request_stop()
                return Action(
                    action_id=self._next_id(),
                    type=ActionType.WAIT,
                    params={"ms": 10},
                    origin="explorer",
                )

        if screen.window_name != "loginForm":
            self._filled_email = False
            self._filled_password = False
        if screen.window_name != "editorForm":
            self._filled_title = False

        if screen.window_name == "loginForm":
            if not self._filled_email:
                self._filled_email = True
                return Action(
                    action_id=self._next_id(),
                    type=ActionType.INPUT_TEXT,
                    target=_find_el(screen, "emailBox").locator,
                    payload="demo@aegis.test",
                    origin="explorer",
                )
            if not self._filled_password:
                self._filled_password = True
                return Action(
                    action_id=self._next_id(),
                    type=ActionType.INPUT_TEXT,
                    target=_find_el(screen, "passwordBox").locator,
                    payload="Aegis-2026",
                    origin="explorer",
                )
            return Action(
                action_id=self._next_id(),
                type=ActionType.TAP,
                target=_find_el(screen, "loginButton").locator,
                origin="explorer",
            )

        if screen.window_name == "mainForm":
            return Action(
                action_id=self._next_id(),
                type=ActionType.TAP,
                target=_find_el(screen, "newNoteButton").locator,
                origin="explorer",
            )

        if screen.window_name == "editorForm":
            if not self._filled_title:
                self._filled_title = True
                return Action(
                    action_id=self._next_id(),
                    type=ActionType.INPUT_TEXT,
                    target=_find_el(screen, "titleBox").locator,
                    payload="A" * 5001,
                    origin="explorer",
                )
            self._filled_title = False
            return Action(
                action_id=self._next_id(),
                type=ActionType.TAP,
                target=_find_el(screen, "saveButton").locator,
                origin="explorer",
            )

        return Action(action_id=self._next_id(), type=ActionType.WAIT, params={"ms": 200}, origin="explorer")


def test_same_crash_deduplicates_to_single_finding(target_dir: Path, tmp_path: Path) -> None:
    config = RunConfig(
        run=RunSection(duration_s=120, phases=["explore"], settle_ms=300),
        explore=ExploreSection(inline_fuzz=False),
    )
    clock = SystemClock()
    ctx = RunContext(master_seed=45, clock=clock)
    run_dir = create_run_dir(tmp_path / "reports", "AegisTargetWin.exe", datetime.now(UTC))
    write_run_manifest(
        run_dir,
        config,
        target_dir,
        Platform.WINDOWS,
        45,
        {"device": "windows-local", "isolation": "none"},
    )
    driver = WindowsDriver(config, clock, run_dir.root, allow_unisolated=True)
    severity = load_severity_rules(default_config_dir() / "severity_rules.yaml")
    strategy = _Wt01TwiceStrategy()

    with EventWriter(run_dir.events_path, clock) as writer:

        def report_hook() -> None:
            run_dir.screen_graph_path.write_text(
                json.dumps(orchestrator.graph.to_json(), ensure_ascii=False, indent=1),
                encoding="utf-8",
            )
            built = build_report(run_dir)
            write_reports(built, run_dir, ("json",), None)

        orchestrator = Orchestrator(
            driver=driver,
            oracles=default_oracles(),
            strategy=strategy,
            ctx=ctx,
            writer=writer,
            config=config,
            severity=severity,
            target=TargetSpec(
                artifact_path=target_dir, platform=Platform.WINDOWS, app_id="AegisTargetWin.exe"
            ),
            report_hook=report_hook,
            scratch_dir=run_dir.scratch_dir,
            evidence_root=run_dir.root,
        )
        strategy.orchestrator = orchestrator
        orchestrator.run()

    assert run_dir.report_json_path.exists()
    report = json.loads(run_dir.report_json_path.read_text(encoding="utf-8"))
    managed = [f for f in report["findings"] if f["rule_id"] == "STAB-CRASH-001"]
    # Başarısızlıkta neyin olduğunu göster: bulgular, sürücü olayları ve koşunun bitiş nedeni.
    events = [
        json.loads(line)
        for line in run_dir.events_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    trail = []
    for e in events:
        data = e.get("data") or {}
        if e.get("kind") in {"device_event", "technical", "recovery", "run_finished", "action_performed"}:
            trail.append((e.get("kind"), (data.get("event") or {}).get("type") or data.get("name")))
        if e.get("kind") == "technical" and data.get("name") == "engine_error":
            trail.append(("engine_error_data", str(data)[:1500]))
        if (data.get("event") or {}).get("type") == "crash_managed":
            crash = data["event"]
            trail.append(
                ("crash_raw", str(crash.get("metadata"))[:400] + " RAW=" + str(crash.get("raw"))[:2500])
            )
    found = [(f["rule_id"], f.get("title")) for f in report["findings"]]
    detail = f"bulgular={found} olaylar={[t for t in trail if t[0] != 'action_performed']}"
    assert len(managed) == 1, detail
    assert managed[0]["occurrences"] == 2, detail
