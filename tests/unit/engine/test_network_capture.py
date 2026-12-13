"""Motor + ağ yakalama: sahiplik, doğrulama, proxy ölümü, özet (A13.2, ADR 0029). Proxy taklittir."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from aegis.core.clock import FakeClock
from aegis.core.errors import DriverError, ProxyError
from aegis.core.events import RunEvent
from aegis.core.findings import Severity
from aegis.core.hints import DynamicHints, StaticResult
from aegis.core.models import AppInfo, NetworkMode, NetworkSpec
from aegis.core.network import CaptureStatus, FlowSummary, TrafficOwner, is_system_host
from aegis.core.rundir import RunDir
from aegis.core.severity import SeverityRules
from aegis.drivers.fake.app_model import FakeAppModel
from aegis.drivers.fake.driver import FakeDriver
from aegis.engine.network_monitor import NetworkMonitor
from aegis.oracles.network.tls_failure import TlsFailureOracle
from aegis.reporting.builder import LIMITATION_NO_NETWORK, LIMITATION_NO_TRAFFIC, build_report

from .helpers import config, run_fake

MODEL: dict[str, Any] = {
    "app_id": "com.t",
    "start": "home",
    "screens": {"home": {"window": ".Main", "elements": [{"id": "go", "type": "button"}]}},
}


def flow(host: str = "api.test", scheme: str = "https", status: int | None = 200) -> FlowSummary:
    return FlowSummary.model_validate(
        {
            "flow_id": "N000001",
            "ts_request": 1.0,
            "scheme": scheme,
            "host": host,
            "port": 443,
            "method": "GET",
            "path": "/x",
            "path_template": "/x",
            "status": status,
        }
    )


def rejection(host: str, confirmed: bool = True) -> dict[str, Any]:
    return {"name": "tls_failed_client", "host": host, "port": 443, "error": "", "confirmed": confirmed}


class FakeCapture:
    """`batches`: her `drain()` çağrısında sırayla dönen (akışlar, bildirimler)."""

    def __init__(self, *batches: tuple[list[FlowSummary], list[dict[str, Any]]], fail: bool = False) -> None:
        self.batches = list(batches)
        self.fail = fail
        self.calls: list[str] = []
        self.watched: tuple[str, ...] = ()
        self.skipped: list[str] = []

    def start(self) -> NetworkSpec:
        self.calls.append("start")
        if self.fail:
            raise ProxyError("port açılamadı")
        return NetworkSpec(mode=NetworkMode.SYSTEM_PROXY, proxy_host="127.0.0.1", proxy_port=8080)

    def watch_strings(self, values: tuple[str, ...]) -> None:
        self.watched = values

    def drain(self) -> tuple[list[FlowSummary], list[dict[str, Any]]]:
        return self.batches.pop(0) if self.batches else ([], [])

    def stop(self) -> str:
        self.calls.append("stop")
        return "graceful"

    def summarize(self, skip_host: Callable[[str], bool]) -> dict[str, Any]:
        self.calls.append("summarize")
        self.skipped = [h for h in ("api.test", "www.google.com", "aegis-x.invalid") if skip_host(h)]
        return {"flows": 1, "endpoints": 1, "hosts": {"https://api.test:443": 1}}


class NetDriver(FakeDriver):
    def __init__(self, order: list[str], fail_release: bool = False) -> None:
        super().__init__(FakeAppModel.model_validate(MODEL), FakeClock())
        self.order = order
        self.released = 0
        self.fail_release = fail_release
        self.network: NetworkSpec | None = None

    def setup(self, target: Any, network: NetworkSpec | None) -> AppInfo:
        self.network = network
        return super().setup(target, network)

    def release_network(self) -> None:
        self.released += 1
        if self.fail_release:
            raise DriverError("adb yok")

    def teardown(self) -> None:
        self.order.append("teardown")
        super().teardown()


def run(
    tmp_path: Path, capture: FakeCapture, **kwargs: Any
) -> tuple[Any, list[RunEvent], NetDriver, list[str]]:
    driver = NetDriver(capture.calls, kwargs.pop("fail_release", False))
    driver.clock = FakeClock()
    result, events, _ = run_fake(
        tmp_path,
        MODEL,
        cfg=config(duration_s=60),
        driver=driver,
        oracles=[TlsFailureOracle()],
        severity=SeverityRules({"NET-TLS-001": Severity.INFO}),
        capture=capture,
        **kwargs,
    )
    (tmp_path / "run.json").write_text("{}", encoding="utf-8")
    return result, events, driver, list(build_report(RunDir(tmp_path)).limitations)


def named(events: list[RunEvent], name: str) -> list[RunEvent]:
    return [e for e in events if e.kind == "technical" and e.data["name"] == name]


# ---------------------------------------------------------------- sahiplik
@pytest.mark.parametrize(
    ("host", "system"),
    [
        ("www.google.com", True),
        ("android.googleapis.com", True),
        ("connectivitycheck.gstatic.com.", True),
        ("google.com.evil.test", False),
        ("mygoogle.com", False),
        ("127.0.0.1", False),
    ],
)
def test_system_hosts(host: str, system: bool) -> None:
    assert is_system_host(host) is system


def test_owner_of_traffic() -> None:
    monitor = NetworkMonitor(["fcm.googleapis.com"])
    assert monitor.owner("api.test", foreign=False) is TrafficOwner.APP
    assert monitor.owner("api.test", foreign=True) is TrafficOwner.FOREIGN
    assert monitor.owner("www.google.com", foreign=False) is TrafficOwner.SYSTEM
    assert monitor.owner("fcm.googleapis.com", foreign=True) is TrafficOwner.APP  # adres APK'da geçiyor
    assert monitor.owner("www.google.com", foreign=True, decrypted=True) is TrafficOwner.APP
    assert monitor.owner("aegis-1.invalid", foreign=False, decrypted=True) is TrafficOwner.TOOL


def test_status_follows_evidence() -> None:
    monitor = NetworkMonitor()
    assert monitor.status is CaptureStatus.NO_TRAFFIC
    monitor.on_flow(flow("connectivitycheck.gstatic.com", "http"), foreign=False)
    monitor.on_tls_failure(rejection("www.google.com"), foreign=False)
    monitor.on_tls_failure(rejection("api.test", confirmed=False), foreign=False)
    assert monitor.status is CaptureStatus.NO_TRAFFIC  # hiçbiri uygulamaya ait kesin kanıt değil
    monitor.on_flow(flow(scheme="http"), foreign=False)
    assert monitor.status is CaptureStatus.HTTP_ONLY
    assert monitor.on_tls_failure(rejection("pinned.test"), foreign=False) is None  # henüz belli değil
    assert monitor.status is CaptureStatus.HTTP_ONLY
    assert [owner for _, owner in monitor.settle()] == [TrafficOwner.APP]
    assert monitor.settle() == []
    assert monitor.status is CaptureStatus.REJECTED
    monitor.on_flow(flow(), foreign=False)
    assert monitor.status is CaptureStatus.PARTIAL
    assert monitor.summary()["ignored"] == {"system": 2}


def test_rejection_after_trust_has_unknown_owner() -> None:
    """Ölçüldü: koşu sırasında başka bir süreç `ad.doubleclick.net`'i reddetti. Uygulama CA'ya güveniyorsa
    APK'da geçmeyen adresin reddi ona yazılmaz; APK'daki ve yerel adresler kesindir."""
    monitor = NetworkMonitor(["pinned.test"])
    assert monitor.on_tls_failure(rejection("cdn.test"), foreign=False) is None
    monitor.on_flow(flow(), foreign=False)
    assert [owner for _, owner in monitor.settle()] == [TrafficOwner.UNKNOWN]
    assert monitor.on_tls_failure(rejection("ads.test"), foreign=False) is TrafficOwner.UNKNOWN
    assert monitor.status is CaptureStatus.VERIFIED
    assert monitor.summary()["unattributed_hosts"] == ["ads.test", "cdn.test"]
    for host in ("pinned.test", "127.0.0.1", "localhost", "10.0.2.2"):
        assert monitor.on_tls_failure(rejection(host), foreign=False) is TrafficOwner.APP


# ---------------------------------------------------------------- koşu
def test_other_process_rejection_is_not_a_finding(tmp_path: Path) -> None:
    capture = FakeCapture(([], []), ([], [rejection("ads.test")]), ([flow()], []))
    result, events, _, notes = run(tmp_path, capture)
    assert result.findings == ()
    assert [e.data["owner"] for e in named(events, "tls_failed_client")] == ["unknown"]
    assert any("sahibi belirlenemedi (ads.test)" in n for n in notes)


def test_verified_capture(tmp_path: Path) -> None:
    capture = FakeCapture(([], []), ([flow(), flow("www.google.com", "http")], [rejection("www.google.com")]))
    result, events, driver, notes = run(tmp_path, capture)
    assert result.reason == "budget_exhausted"
    assert driver.network is not None
    flows = [e.data for e in events if e.kind == "network_flow"]
    assert [(d["flow"]["host"], d["owner"]) for d in flows] == [("api.test", "app")]
    assert len(named(events, "capture_check")) == 1
    assert result.findings == ()  # negatif kontrol: sistem servisinin reddi NET-TLS-001 değildir
    assert result.network is not None
    assert (result.network["status"], result.network["endpoints"]) == ("verified", 1)
    assert capture.skipped == ["www.google.com", "aegis-x.invalid"]
    assert capture.calls == ["start", "teardown", "stop", "summarize"]  # önce cihaz ayrılır, sonra proxy
    assert LIMITATION_NO_NETWORK not in notes
    assert not any("HTTPS içeriği" in n for n in notes)


def test_rejected_ca_is_reported(tmp_path: Path) -> None:
    capture = FakeCapture(([], []), ([], [rejection("api.test"), rejection("api.test", confirmed=False)]))
    result, events, _, notes = run(tmp_path, capture)
    assert [(f.rule_id, f.occurrences) for f in result.findings] == [("NET-TLS-001", 1)]
    assert "api.test" in result.findings[0].title
    check = named(events, "capture_check")[0]
    assert check.data["status"] == "rejected"
    assert check.ts >= 30  # doğrulama penceresi dolunca
    assert any("HTTPS içeriği görülemedi (api.test)" in n and "aegis cert export" in n for n in notes)


def test_no_traffic_and_server_certificate_notes(tmp_path: Path) -> None:
    _, _, _, notes = run(tmp_path, FakeCapture())
    assert LIMITATION_NO_TRAFFIC in notes
    server = {"name": "tls_failed_server", "host": "api.test", "port": 443, "error": "self-signed"}
    (tmp_path / "b").mkdir()
    _, _, _, notes = run(tmp_path / "b", FakeCapture(([], [server])))
    assert any("network.upstream_insecure" in n and "api.test" in n for n in notes)


def test_proxy_death_releases_the_device(tmp_path: Path) -> None:
    died = {"name": "proxy_died", "exit_code": -9}
    result, events, driver, notes = run(tmp_path, FakeCapture(([flow()], []), ([], [died])))
    assert result.reason == "budget_exhausted"  # koşu sürer
    assert driver.released == 1
    assert named(events, "network_released")
    assert any(n.startswith("Ağ yakalama kesildi") for n in notes)


def test_failed_release_is_a_limitation(tmp_path: Path) -> None:
    capture = FakeCapture(([], []), ([], [{"name": "proxy_died", "exit_code": 1}]))
    _, _, _, notes = run(tmp_path, capture, fail_release=True)
    assert any("ağsız kaldı" in n for n in notes)


def test_run_continues_when_proxy_does_not_start(tmp_path: Path) -> None:
    capture = FakeCapture(fail=True)
    result, _, driver, notes = run(tmp_path, capture)
    assert result.reason == "budget_exhausted"
    assert driver.network is None
    assert result.network is None
    assert any("Ağ yakalama başlatılamadı (port açılamadı)" in n for n in notes)
    assert "stop" not in capture.calls


def test_static_hosts_count_as_the_app(tmp_path: Path) -> None:
    """Uygulama Google adresi kullanıyorsa (ör. Firebase) reddi sistem gürültüsü sayılmaz."""

    def static() -> StaticResult:
        return StaticResult(
            app=AppInfo(app_id="com.t"), hints=DynamicHints(candidate_hosts=("fcm.googleapis.com",))
        )

    capture = FakeCapture(([], []), ([], [rejection("fcm.googleapis.com"), rejection("www.google.com")]))
    result, *_ = run(tmp_path, capture, static=static)
    assert [f.title for f in result.findings] == ["HTTPS içeriği görülemedi: fcm.googleapis.com"]
