"""A13.2 cihaz ölçütleri — `aegis run --enable-proxy` gerçek emülatörde ve gerçek backend ile:

- debug build (gömülü CA): HTTPS akışları görülür, `NET-TLS-001` ÇIKMAZ (sistem servislerinin reddi sayılmaz),
- release build: `NET-TLS-001` + sınırlama,
- koşu sürerken proxy öldürülür: cihaz doğrudan ağa döner, koşu tamamlanır,
- hedefli aksiyonlarla T06, T09, X11, X12 (A13.3) bulunur,
- teardown sonrası `http_proxy` ve `adb reverse` özgün durumdadır.

Debug build'e CA gömülmüş olmalı (AegisTarget README: `aegis cert export` + `assembleDebug`).
"""

from __future__ import annotations

import json
import os
import random
import signal
import subprocess
import sys
import threading
import time
import zipfile
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, ClassVar

import pytest

pytest.importorskip("mitmproxy")

import httpx

from aegis.cli.authz import authz_scope, build_tester
from aegis.cli.network import build_capture, network_oracles
from aegis.core.clock import SystemClock
from aegis.core.config import RunConfig, default_config_dir
from aegis.core.events import EventReader, EventWriter, RunEvent
from aegis.core.models import Action, ActionType, Platform, ScreenState, TargetSpec
from aegis.core.report import Report
from aegis.core.rundir import create_run_dir
from aegis.core.seeds import RunContext
from aegis.core.severity import load_severity_rules
from aegis.drivers.android.adb import AdbClient
from aegis.drivers.android.device_state import VPN_CLIENT
from aegis.drivers.android.driver import AndroidDriver
from aegis.engine.orchestrator import Orchestrator
from aegis.engine.strategies.base import ExplorationStrategy
from aegis.engine.strategies.random_walk import RandomWalk
from aegis.network.proxy_manager import CA_CERT_NAME, ProxyManager, default_ca_dir
from aegis.oracles.base import Oracle
from aegis.oracles.network.tls_failure import TlsFailureOracle
from aegis.reporting.builder import build_report

from .test_android_a6_device import AEGIS_APK, LOGIN_FLOW, PKG, ROOT

RELEASE_APK = AEGIS_APK.parents[1] / "release/app-release.apk"
DIRECT_APK = AEGIS_APK.parents[1] / "direct/app-direct.apk"
BACKEND = ROOT / "test-targets/backend/serve.py"
PASSWORD = "Aegis-2026"
pytestmark = [
    pytest.mark.device,
    pytest.mark.timeout(180),  # kurulum + koşu + kapanış
    pytest.mark.skipif(not AEGIS_APK.is_file(), reason="AegisTarget derlenmemiş"),
]


class Scripted(ExplorationStrategy):
    """Adımları sırayla yapar; hedef öğe ekranda değilse ve adımlar bitince bekler."""

    name: ClassVar[str] = "scripted"

    def __init__(self, steps: list[tuple[ActionType, str, dict[str, Any]]]) -> None:
        self.steps = list(steps)

    def next_action(self, screen: ScreenState, *_: Any) -> Action:
        if self.steps:
            kind, rid, fields = self.steps[0]
            element = next((e for e in screen.elements if e.locator.resource_id == rid), None)
            if element is not None:
                self.steps.pop(0)
                return Action(action_id="", type=kind, target=element.locator, origin="explorer", **fields)
        return Action(action_id="", type=ActionType.WAIT, params={"ms": 1000}, origin="explorer")


def _ca_embedded(apk_path: Path = AEGIS_APK) -> bool:
    ca = default_ca_dir() / CA_CERT_NAME
    if not ca.is_file():
        return False
    with zipfile.ZipFile(apk_path) as apk:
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


@contextmanager
def running_backend() -> Iterator[None]:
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


@pytest.fixture(scope="module")
def backend() -> Iterator[None]:
    with running_backend():
        yield


def network_state(adb: AdbClient) -> tuple[str, str, str]:
    """(ayar, etkin proxy, adb reverse). Etkin değer ayardan ayrı tutulur ve gecikmeli güncellenir."""
    time.sleep(1)
    effective = adb.shell("settings", "get", "global", "global_http_proxy_host").stdout.strip()
    return (
        adb.shell("settings", "get", "global", "http_proxy").stdout.strip(),
        "" if effective == "null" else effective,  # hiç proxy kullanılmamış cihazda "null", sonra boş
        adb.run("reverse", "--list").stdout.strip(),
    )


def capture_run(
    adb: AdbClient,
    root: Path,
    apk: Path,
    duration: int,
    during: Callable[[ProxyManager], None] | None = None,
    *,
    strategy: ExplorationStrategy | None = None,
    oracles: Sequence[Oracle] = (),
    network: dict[str, Any] | None = None,
    run: dict[str, Any] | None = None,
    setup_flows: dict[str, Any] | None = None,
    scope_file: Path | None = None,
) -> tuple[Report, list[RunEvent]]:
    config = RunConfig.model_validate(
        {
            "run": {"duration_s": duration, **({"phases": ["explore"]} if strategy else {}), **(run or {})},
            "explore": {"inline_fuzz": strategy is None, "stuck_after_actions": 50},
            "setup_flows": setup_flows or LOGIN_FLOW,
            "authz": {"enabled": scope_file is not None, "scope_file": str(scope_file or "")},
            "network": {
                "enabled": True,
                "upstream_insecure": True,
                "verify_window_s": 15,
                **(network or {}),
            },
        }
    )
    adb.run("uninstall", PKG, check=False)  # giriş akışı (POST /login) baştan görülsün
    run_dir = create_run_dir(root, PKG, datetime.now(UTC))
    run_dir.write_manifest({"started_at": ""})
    clock = SystemClock()
    driver = AndroidDriver(adb, config, clock, random.Random(0), run_dir.guard_path, "a13")
    emulator = driver.device_info().is_emulator
    with EventWriter(run_dir.events_path, clock) as writer:
        capture = build_capture(config, run_dir, PKG, emulator)
        scope = authz_scope(config)
        tester = (
            build_tester(
                config,
                scope,
                clock,
                capture.flows_path,
                run_dir.network_dir,
                sessions=capture.sessions,
                emulator=emulator,
            )
            if scope is not None
            else None
        )
        worker = threading.Thread(target=during, args=(capture,)) if during else None
        orchestrator = Orchestrator(
            driver=driver,
            oracles=oracles or [TlsFailureOracle()],
            strategy=strategy or RandomWalk(driver.capabilities()),
            ctx=RunContext(13, clock),
            writer=writer,
            config=config,
            severity=load_severity_rules(default_config_dir() / "severity_rules.yaml"),
            target=TargetSpec(artifact_path=apk, platform=Platform.ANDROID, app_id=PKG),
            evidence_root=run_dir.root,
            capture=capture,
            authz=tester,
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
    assert report.summary.endpoints >= 3  # Ayarlar açıldıysa /admin/stats da var
    assert [f.rule_id for f in report.findings] == []  # negatif kontrol: NET-TLS-001 yok
    stamps = [(e.ts, e.data["flow"]["ts_request"]) for e in events if e.kind == "network_flow"]
    assert all(0 <= request <= seen for seen, request in stamps)  # akışlar koşunun zaman ekseninde


def test_t06_t09_and_server_bugs(adb: AdbClient, backend: None, tmp_path: Path) -> None:
    """A13.3: hedefli aksiyonlarla T06, T09, X11, X12; akışlar onları tetikleyen aksiyona bağlanır."""
    if not _ca_embedded():
        pytest.skip("debug APK'da bu bilgisayarın CA'sı yok (AegisTarget README, `aegis cert export`)")
    script = [
        (ActionType.TAP, "new_note", {}),
        (ActionType.INPUT_TEXT, f"{PKG}:id/note_title", {"payload": "cift"}),
        (ActionType.RAPID_TAP, f"{PKG}:id/save_button", {"params": {"count": 6, "interval_ms": 50}}),
        (ActionType.TAP, "open_search", {}),
        (
            ActionType.INPUT_TEXT,
            f"{PKG}:id/search_query",
            {"payload": "aegis'\"", "payload_id": "sqli.unbalanced"},
        ),
        (ActionType.TAP, f"{PKG}:id/search_button", {}),
        (
            ActionType.INPUT_TEXT,
            f"{PKG}:id/search_query",
            {"payload": "<img src=x onerror=alert(1)>", "payload_id": "xss.basic"},
        ),
        (ActionType.TAP, f"{PKG}:id/search_button", {}),
    ]
    report, events = capture_run(
        adb, tmp_path, AEGIS_APK, 30, strategy=Scripted(script), oracles=network_oracles()
    )
    found = {f.rule_id: f for f in report.findings}
    assert set(found) == {"NET-CLEAR-002", "NET-DUP-001", "NET-5XX-002", "NET-REFL-001"}
    assert found["NET-CLEAR-002"].title.endswith("POST /login")
    assert found["NET-DUP-001"].title.endswith("POST /notes")
    assert all("network_flow" in {e.kind.value for e in f.evidence} for f in report.findings)

    actions = {e.data["action"]["action_id"]: e.data["action"] for e in events if e.kind == "action_planned"}
    triggers = {
        (e.data["flow"]["method"], e.data["flow"]["path"]): actions[e.data["triggered_by_action"]]
        for e in events
        if e.kind == "network_flow" and e.data["triggered_by_action"]
    }
    assert triggers[("POST", "/login")]["target"]["resource_id"] == f"{PKG}:id/login_button"
    assert triggers[("POST", "/notes")]["type"] == "rapid_tap"
    assert triggers[("GET", "/search/page")]["target"]["resource_id"] == f"{PKG}:id/search_button"

    doc = json.loads(next(tmp_path.rglob("openapi.json")).read_text(encoding="utf-8"))
    assert {"/login", "/health", "/notes", "/notes/{id}", "/search", "/search/page"} == set(doc["paths"])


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


def ca_traces(adb: AdbClient) -> str:
    """Cihazda kalan bağlama, klasör ve izleyici süreci."""
    script = (
        "grep aegis_ca /proc/mounts; ls -d /mnt/aegis_ca 2>/dev/null; ps -A -o ARGS | grep '[a]m_proc_start'"
    )
    return adb.shell("sh", "-c", script, check=False).stdout.strip()


def test_release_build_https_with_system_ca(adb: AdbClient, backend: None, tmp_path: Path) -> None:
    """A13.4 (ADR 0031): CA yalnızca hedef uygulamaya sistem CA'sı gibi görünür."""
    if not RELEASE_APK.is_file():
        pytest.skip("release APK derlenmemiş (assembleRelease)")
    if adb.shell("su", "0", "id", "-u", check=False).stdout.strip() != "0":
        pytest.skip("root'lu emülatör gerekiyor (Google APIs imajı)")
    before = network_state(adb)
    assert ca_traces(adb) == ""
    stores: dict[str, int] = {}

    def count_certs(_: ProxyManager) -> None:
        """Koşu sürerken: uygulama fazladan bir CA görür, zygote ve sistem görmez."""
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline and "app" not in stores:
            time.sleep(1)
            mount = adb.shell("su", "0", "sh", "-c", "ls -d /mnt/aegis_ca/certs", check=False).stdout.strip()
            pid = adb.shell("pidof", PKG, check=False).stdout.split()
            if not mount or not pid:
                continue
            time.sleep(1)
            for name, process in (("app", pid[0]), ("zygote", "$(pidof zygote64)"), ("init", "1")):
                script = (
                    "d=/apex/com.android.conscrypt/cacerts; [ -d $d ] || d=/system/etc/security/cacerts; "
                    f"nsenter --mount=/proc/{process}/ns/mnt -- /system/bin/ls $d | wc -l"
                )
                stores[name] = int(adb.shell("su", "0", "sh", "-c", script).stdout.strip() or 0)

    report, events = capture_run(
        adb, tmp_path, RELEASE_APK, 40, during=count_certs, network={"ca_strategy": "system_store_root"}
    )
    assert {("https", "/health", 200), ("https", "/notes", 200)} <= flows(events)
    assert report.network["status"] == "verified"
    assert "NET-TLS-001" not in {f.rule_id for f in report.findings}
    notices = [e.data["name"] for e in events if e.kind == "technical" and "name" in e.data]
    assert "ca_injected" in notices
    assert not {"ca_injection_failed", "ca_watcher_stopped"} & set(notices)
    assert stores["app"] == stores["init"] + 1
    assert stores["zygote"] == stores["init"]
    assert network_state(adb) == before
    assert ca_traces(adb) == ""


def test_wireguard_sees_an_app_that_ignores_the_proxy(adb: AdbClient, backend: None, tmp_path: Path) -> None:
    """A13.4 (ADR 0032): aynı uygulama `system_proxy` ile hiç görünmez, tünelle bütünüyle görünür."""
    if not DIRECT_APK.is_file() or not _ca_embedded(DIRECT_APK):
        pytest.skip("`direct` APK yok ya da bu bilgisayarın CA'sını içermiyor (assembleDirect)")
    if not adb.shell("pm", "path", VPN_CLIENT, check=False).stdout.strip():
        pytest.skip("WireGuard uygulaması kurulu değil (`aegis net wireguard`)")
    before = network_state(adb)
    report, events = capture_run(adb, tmp_path / "proxy", DIRECT_APK, 20)
    assert flows(events) == set()
    assert any("network.mode: wireguard" in note for note in report.limitations)

    report, events = capture_run(adb, tmp_path / "tunnel", DIRECT_APK, 30, network={"mode": "wireguard"})
    assert {("http", "/login", 200), ("https", "/health", 200), ("https", "/notes", 200)} <= flows(events)
    assert report.network["status"] == "verified"
    assert {host.split("://")[1].split(":")[0] for host in report.network["hosts"]} == {"10.0.2.2"}
    assert [f.rule_id for f in report.findings] == []
    assert network_state(adb) == before
    assert adb.shell("pidof", VPN_CLIENT, check=False).stdout.strip() == ""  # tünel kapandı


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
