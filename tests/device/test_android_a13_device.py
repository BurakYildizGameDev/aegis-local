"""A13.2 cihaz ölçütleri — `aegis run --enable-proxy` gerçek emülatörde ve gerçek backend ile:

- debug build (gömülü CA): HTTPS akışları görülür, `NET-TLS-001` ÇIKMAZ (sistem servislerinin reddi sayılmaz),
- release build: `NET-TLS-001` + sınırlama,
- koşu sürerken proxy öldürülür: cihaz doğrudan ağa döner, koşu tamamlanır,
- teardown sonrası `http_proxy` ve `adb reverse` özgün durumdadır.

Debug build'e CA gömülmüş olmalı (AegisTarget README: `aegis cert export` + `assembleDebug`).
"""

from __future__ import annotations

import os
import random
import signal
import subprocess
import sys
import threading
import time
import zipfile
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest

pytest.importorskip("mitmproxy")

from aegis.cli.network import build_capture
from aegis.core.clock import SystemClock
from aegis.core.config import RunConfig, default_config_dir
from aegis.core.events import EventReader, EventWriter, RunEvent
from aegis.core.models import Platform, TargetSpec
from aegis.core.report import Report
from aegis.core.rundir import create_run_dir
from aegis.core.seeds import RunContext
from aegis.core.severity import load_severity_rules
from aegis.drivers.android.adb import AdbClient
from aegis.drivers.android.driver import AndroidDriver
from aegis.engine.orchestrator import Orchestrator
from aegis.engine.strategies.random_walk import RandomWalk
from aegis.network.proxy_manager import CA_CERT_NAME, ProxyManager, default_ca_dir
from aegis.oracles.network.tls_failure import TlsFailureOracle
from aegis.reporting.builder import build_report

from .test_android_a6_device import AEGIS_APK, LOGIN_FLOW, PKG, ROOT

RELEASE_APK = AEGIS_APK.parents[1] / "release/app-release.apk"
BACKEND = ROOT / "test-targets/backend/serve.py"
PASSWORD = "Aegis-2026"
pytestmark = [
    pytest.mark.device,
    pytest.mark.skipif(not AEGIS_APK.is_file(), reason="AegisTarget derlenmemiş"),
]


def _ca_embedded() -> bool:
    ca = default_ca_dir() / CA_CERT_NAME
    if not ca.is_file():
        return False
    with zipfile.ZipFile(AEGIS_APK) as apk:
        wanted = ca.read_bytes().split()
        return any(
            apk.read(n).split() == wanted
            for n in apk.namelist()
            if n.startswith("res/") and n.endswith(".pem")
        )


def _up() -> bool:
    try:
        return httpx.get("http://127.0.0.1:8000/health", timeout=1).status_code == 200
    except httpx.HTTPError:
        return False


@pytest.fixture(scope="module")
def backend() -> Iterator[None]:
    if _up():  # kullanıcının açık backend'ine dokunulmaz
        yield
        return
    process = subprocess.Popen(
        [sys.executable, str(BACKEND)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
    )
    try:
        deadline = time.monotonic() + 20
        while not _up():
            assert process.poll() is None, "backend başlamadı"
            assert time.monotonic() < deadline, "backend yanıt vermiyor"
            time.sleep(0.3)
        yield
    finally:
        process.terminate()
        process.wait(10)


def network_state(adb: AdbClient) -> tuple[str, str, str]:
    """(ayar, etkin proxy, adb reverse). Etkin değer ayardan ayrı tutulur ve gecikmeli güncellenir."""
    time.sleep(1)
    return (
        adb.shell("settings", "get", "global", "http_proxy").stdout.strip(),
        adb.shell("settings", "get", "global", "global_http_proxy_host").stdout.strip(),
        adb.run("reverse", "--list").stdout.strip(),
    )


def capture_run(
    adb: AdbClient, root: Path, apk: Path, duration: int, during: Callable[[ProxyManager], None] | None = None
) -> tuple[Report, list[RunEvent]]:
    config = RunConfig.model_validate(
        {
            "run": {"duration_s": duration},
            "setup_flows": LOGIN_FLOW,
            "network": {"enabled": True, "upstream_insecure": True, "verify_window_s": 15},
        }
    )
    adb.run("uninstall", PKG, check=False)  # giriş akışı (POST /login) baştan görülsün
    run_dir = create_run_dir(root, PKG, datetime.now(UTC))
    run_dir.write_manifest({"started_at": ""})
    clock = SystemClock()
    driver = AndroidDriver(adb, config, clock, random.Random(0), run_dir.guard_path, "a13")
    with EventWriter(run_dir.events_path, clock) as writer:
        capture = build_capture(config, run_dir, PKG)
        worker = threading.Thread(target=during, args=(capture,)) if during else None
        orchestrator = Orchestrator(
            driver=driver,
            oracles=[TlsFailureOracle()],
            strategy=RandomWalk(driver.capabilities()),
            ctx=RunContext(13, clock),
            writer=writer,
            config=config,
            severity=load_severity_rules(default_config_dir() / "severity_rules.yaml"),
            target=TargetSpec(artifact_path=apk, platform=Platform.ANDROID, app_id=PKG),
            capture=capture,
        )
        if worker:
            worker.start()
        result = orchestrator.run()
        if worker:
            worker.join()
    assert result.reason == "budget_exhausted", result.error
    assert PASSWORD not in run_dir.events_path.read_text(encoding="utf-8")
    assert PASSWORD not in (run_dir.network_dir / "flows.jsonl").read_text(encoding="utf-8")
    return build_report(run_dir), list(EventReader(run_dir.events_path))


def flows(events: list[RunEvent]) -> set[tuple[str, str, int | None]]:
    found = [e.data["flow"] for e in events if e.kind == "network_flow"]
    return {(f["scheme"], f["path"], f["status"]) for f in found}


def test_debug_build_https_is_visible(adb: AdbClient, backend: None, tmp_path: Path) -> None:
    if not _ca_embedded():
        pytest.skip("debug APK'da bu bilgisayarın CA'sı yok (AegisTarget README, `aegis cert export`)")
    before = network_state(adb)
    report, events = capture_run(adb, tmp_path, AEGIS_APK, 40)
    assert network_state(adb) == before
    assert {("http", "/login", 200), ("https", "/health", 200), ("https", "/notes", 200)} <= flows(events)
    assert report.network["status"] == "verified"
    assert report.summary.endpoints == 3
    assert [f.rule_id for f in report.findings] == []  # negatif kontrol: NET-TLS-001 yok
    stamps = [(e.ts, e.data["flow"]["ts_request"]) for e in events if e.kind == "network_flow"]
    assert all(0 <= request <= seen for seen, request in stamps)  # akışlar koşunun zaman ekseninde


def test_release_build_reports_tls_rejection(adb: AdbClient, backend: None, tmp_path: Path) -> None:
    if not RELEASE_APK.is_file():
        pytest.skip("release APK derlenmemiş (assembleRelease)")
    before = network_state(adb)
    report, events = capture_run(adb, tmp_path, RELEASE_APK, 30)
    assert network_state(adb) == before
    assert [(f.rule_id, f.title) for f in report.findings] == [
        ("NET-TLS-001", "HTTPS içeriği görülemedi: 127.0.0.1")
    ]
    assert report.network["rejected_hosts"] == ["127.0.0.1"]
    assert any("HTTPS içeriği görülemedi (127.0.0.1)" in note for note in report.limitations)
    assert not any(scheme == "https" for scheme, _, _ in flows(events))


def test_proxy_death_returns_device_to_direct_network(adb: AdbClient, backend: None, tmp_path: Path) -> None:
    before = network_state(adb)
    states: list[tuple[str, str, str]] = []

    def kill(capture: ProxyManager) -> None:
        while not capture.alive or capture.spec is None:
            time.sleep(0.2)
        time.sleep(12)  # kurulum ve başlatma bitsin
        states.append(network_state(adb))
        assert capture.pid is not None
        os.kill(capture.pid, signal.SIGTERM)  # Windows'ta da anında sonlandırır
        time.sleep(10)
        states.append(network_state(adb))

    report, events = capture_run(adb, tmp_path, AEGIS_APK, 45, kill)
    assert states[0][0].startswith("127.0.0.1:")
    assert states[0][2]  # adb reverse kurulu
    assert states[1] == before  # koşu sürerken geri alındı
    assert network_state(adb) == before
    names = [e.data["name"] for e in events if e.kind == "technical"]
    assert names.count("proxy_died") == 1
    assert "network_released" in names
    assert any(note.startswith("Ağ yakalama kesildi") for note in report.limitations)
