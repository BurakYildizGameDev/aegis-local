"""W6 — Windows telemetri, depolama ve log gizliliği (WT04–WT07, ADR 0044).

Gerçek masaüstünü sürer: yalnızca GitHub Windows makinelerinde `-m windows` ile çalışır.
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

import pytest
from tests.windows.helpers import TEST_PASSWORD, launch, login, tap, wait_window

from aegis.core.events import RunEvent
from aegis.core.models import Action, ActionType, DeviceEvent, DeviceEventType, TelemetrySnapshot
from aegis.drivers.windows.driver import WindowsDriver
from aegis.oracles.handle_trend import WARMUP_S, HandleTrendOracle

pytestmark = [pytest.mark.windows, pytest.mark.skipif(sys.platform != "win32", reason="yalnızca Windows")]


@pytest.fixture
def fixed_target_dir() -> Path:
    value = os.environ.get("AEGIS_WIN_TARGET_FIXED")
    if not value or not Path(value).is_dir():
        pytest.skip("AEGIS_WIN_TARGET_FIXED taşınabilir uygulama klasörü gerekli")
    return Path(value)


def _telemetry_event(seq: int, snap: TelemetrySnapshot) -> RunEvent:
    return RunEvent(
        seq=seq, ts=snap.timestamp, kind="telemetry", data={"snapshot": snap.model_dump(mode="json")}
    )


def _close_leak_form(driver: WindowsDriver) -> None:
    res = driver.perform(Action(action_id="back-leak", type=ActionType.BACK, origin="explorer"))
    assert res.ok, res
    wait_window(driver, "mainForm")


def _log_matches(driver: WindowsDriver, timeout_s: float = 10.0) -> list[DeviceEvent]:
    found: list[DeviceEvent] = []
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        found += [ev for ev in driver.drain_events() if ev.type is DeviceEventType.LOG_MATCH]
        if any(ev.metadata.get("channel") == "debug_output" for ev in found):
            return found
        time.sleep(0.25)
    return found


def test_wt04_gdi_growth_on_leak_screen(target_dir: Path, tmp_path: Path) -> None:
    driver = launch(target_dir, tmp_path)
    oracle = HandleTrendOracle()
    findings = []
    seq = 0

    def sample() -> TelemetrySnapshot:
        nonlocal seq
        snap = driver.collect_telemetry()
        assert snap.process_alive
        seq += 1
        findings.extend(oracle.on_event(None, _telemetry_event(seq, snap)))  # type: ignore[arg-type]
        return snap

    try:
        first = sample()
        main = login(driver)
        # Isınma süresi dolana dek taban sayılmaz; sonra iki taban örneği.
        time.sleep(max(0.0, WARMUP_S + 1.0 - (driver.collect_telemetry().timestamp - first.timestamp)))
        base = sample()
        sample()
        for _ in range(3):
            tap(driver, main, "leakButton")
            wait_window(driver, "leakForm")
            _close_leak_form(driver)
            main = driver.get_screen()
            sample()
        for _ in range(2):
            time.sleep(0.5)
            last = sample()
        findings.extend(oracle.finalize(None))  # type: ignore[arg-type]

        growth = last.metrics["gdi_objects"] - base.metrics["gdi_objects"]
        assert growth >= 140, (base.metrics, last.metrics)
        assert last.metrics["user_objects"] > 0
        assert last.metrics["handles"] > 0
        gdi = [f for f in findings if f.extra.get("series") == "gdi_objects"]
        assert len(gdi) == 1, findings
        assert gdi[0].rule_id == "PERF-HANDLE-001"
    finally:
        driver.teardown()


def test_wt05_wt06_password_in_draft_file_and_registry(target_dir: Path, tmp_path: Path) -> None:
    driver = launch(target_dir, tmp_path)
    try:
        login(driver)
        scan = driver.scan_storage((TEST_PASSWORD,))
        assert scan.supported, scan
        assert scan.error is None, scan
        keys = {(h.store, h.path, h.location) for h in scan.hits}
        assert ("files", r"%APPDATA%\AegisTargetWin\login_draft.json", "") in keys, scan
        assert ("registry", r"HKCU\Software\AegisTargetWin", "LastPassword") in keys, scan
        # DPAPI ile korunan secure.bin ve uygulamanın kendi ikilileri bulgu vermez.
        assert not any(h.path.endswith(("secure.bin", ".dll", ".exe")) for h in scan.hits), scan
        assert all(TEST_PASSWORD not in h.excerpt for h in scan.hits)
    finally:
        driver.teardown()


def test_wt07_password_in_debug_output(target_dir: Path, tmp_path: Path) -> None:
    driver = launch(target_dir, tmp_path)
    try:
        driver.watch_strings((TEST_PASSWORD,))
        login(driver)
        matches = _log_matches(driver)
        debug = [ev for ev in matches if ev.metadata.get("channel") == "debug_output"]
        assert debug, matches
        assert debug[0].metadata["value"] == TEST_PASSWORD
        assert debug[0].metadata["own"] is True
        assert "AegisLogin" in debug[0].raw
        lines = driver.drain_log_lines()
        assert any("AegisLogin" in line.text for line in lines), lines
    finally:
        driver.teardown()


def test_fixed_build_keeps_password_out_of_storage_and_logs(fixed_target_dir: Path, tmp_path: Path) -> None:
    driver = launch(fixed_target_dir, tmp_path)
    try:
        driver.watch_strings((TEST_PASSWORD,))
        main = login(driver)
        for _ in range(3):
            tap(driver, main, "leakButton")
            wait_window(driver, "leakForm")
            _close_leak_form(driver)
            main = driver.get_screen()
        scan = driver.scan_storage((TEST_PASSWORD,))
        assert scan.supported, scan
        assert scan.error is None, scan
        assert scan.files_scanned >= 1, scan  # session.json, secure.bin (DPAPI)
        assert scan.hits == (), scan
        time.sleep(2.0)
        leaks = [ev for ev in driver.drain_events() if ev.type is DeviceEventType.LOG_MATCH]
        assert leaks == [], leaks
    finally:
        driver.teardown()
