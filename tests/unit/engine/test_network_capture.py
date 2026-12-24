"""Motor + ağ yakalama: sahiplik, doğrulama, proxy ölümü, özet (A13.2, ADR 0029). Proxy taklittir."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from aegis.core.clock import FakeClock
from aegis.core.config import ChaosConfig, EvidenceSection, NetworkSection
from aegis.core.errors import DriverError, ProxyError
from aegis.core.events import EventWriter, RunEvent
from aegis.core.findings import Confidence, Finding, FindingCategory, Severity
from aegis.core.hints import DynamicHints, StaticResult
from aegis.core.models import Action, ActionType, AppInfo, Bounds, Locator, NetworkMode, NetworkSpec
from aegis.core.network import CaptureStatus, FlowSummary, TrafficOwner, is_system_host
from aegis.core.rundir import RunDir, create_run_dir
from aegis.core.severity import SeverityRules
from aegis.drivers.fake.app_model import FakeAppModel
from aegis.drivers.fake.driver import FakeDriver
from aegis.engine.evidence_collector import EvidenceCollector
from aegis.engine.network_monitor import NetworkMonitor
from aegis.oracles.network.tls_failure import TlsFailureOracle
from aegis.reporting.builder import LIMITATION_NO_NETWORK, LIMITATION_NO_TRAFFIC, build_report
from aegis.reporting.html_report import render_html

from .helpers import config, run_fake

BOUNDS = Bounds(x1=0, y1=0, x2=10, y2=10)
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
        self.mode = NetworkMode.SYSTEM_PROXY
        self.batches = list(batches)
        self.fail = fail
        self.calls: list[str] = []
        self.watched: tuple[str, ...] = ()
        self.skipped: list[str] = []

    def start(self) -> NetworkSpec:
        self.calls.append("start")
        if self.fail:
            raise ProxyError("port açılamadı")
        return NetworkSpec(mode=self.mode, proxy_host="127.0.0.1", proxy_port=8080)

    def watch_strings(self, values: tuple[str, ...]) -> None:
        self.watched = values

    def drain(self) -> tuple[list[FlowSummary], list[dict[str, Any]]]:
        return self.batches.pop(0) if self.batches else ([], [])

    def set_chaos(self, active: bool) -> None:
        self.chaos = active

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
        cfg=kwargs.pop("cfg", None) or config(duration_s=60),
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


def test_app_without_network_permission_owns_no_traffic(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Kör oyun turunda ölçüldü: internet izni olmayan oyuna başka süreçlerin reddi yazılıyordu."""
    setup = FakeDriver.setup
    monkeypatch.setattr(
        FakeDriver,
        "setup",
        lambda self, *a: setup(self, *a).model_copy(update={"network_access": False}),
    )
    result, events, _, notes = run(tmp_path, FakeCapture(([], []), ([], [rejection("c.tenor.com")])))
    assert result.findings == ()
    assert [e.data["owner"] for e in named(events, "tls_failed_client")] == ["system"]
    assert not any("HTTPS içeriği" in n for n in notes)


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


def test_failed_ca_injection_is_a_limitation(tmp_path: Path) -> None:
    notice = {"name": "ca_injection_failed", "error": "4242 izin yok"}
    *_, notes = run(tmp_path, FakeCapture(([], []), ([flow()], [notice])))
    assert any("bazı süreçlerine eklenemedi (4242 izin yok)" in n for n in notes)


def test_everything_in_the_tunnel_belongs_to_the_app(tmp_path: Path) -> None:
    """WireGuard tüneli yalnızca hedef uygulamayı kapsar: Google adresleri ve retler de onundur (ADR 0032)."""
    capture = FakeCapture(([], []), ([flow("www.google.com")], [rejection("ads.test")]))
    capture.mode = NetworkMode.WIREGUARD
    result, events, _, notes = run(tmp_path, capture)
    flows = [e.data for e in events if e.kind == "network_flow"]
    assert [(d["flow"]["host"], d["owner"], d["certain"]) for d in flows] == [("www.google.com", "app", True)]
    assert [f.rule_id for f in result.findings] == ["NET-TLS-001"]
    assert any("WireGuard tüneliyle" in n for n in notes)
    assert not any("yok sayan kütüphanelerin" in n for n in notes)


def test_silent_app_gets_advice_for_the_mode(tmp_path: Path) -> None:
    for name in ("a", "b"):
        (tmp_path / name).mkdir()
    *_, notes = run(tmp_path / "a", FakeCapture())
    assert any("network.mode: wireguard" in n for n in notes)
    capture = FakeCapture()
    capture.mode = NetworkMode.WIREGUARD
    *_, notes = run(tmp_path / "b", capture)
    assert any("10.0.2.2" in n for n in notes)


def timed_flow(ts: float, method: str = "POST", n: int = 1) -> FlowSummary:
    return flow().model_copy(
        update={"flow_id": f"N{n:06d}", "ts_request": ts, "method": method, "status": 201}
    )


def test_flow_is_tied_to_the_action_that_caused_it(tmp_path: Path) -> None:
    """İstek, kendi anındaki aksiyona bağlanır; motorun akışı okuduğu ana değil."""
    _, _, orch = run_fake(tmp_path, MODEL, cfg=config(duration_s=10), capture=FakeCapture())
    spans = list(orch._spans)
    base = orch.writer.started_at
    tap = next(i for i, s in enumerate(spans) if s[2].type.value == "tap")
    started, ended, action = spans[tap]
    assert orch._trigger(started + 0.001) == action
    following = [s for s in spans[tap + 1 :] if s[0] > ended]
    if following:
        assert orch._trigger(following[0][0] - 0.001) == action
    last = spans[-1]
    assert orch._trigger(last[1] + 4.9) == last[2]
    assert orch._trigger(last[1] + 5.1) is None  # korelasyon penceresi doldu (ör. arka plan yoklaması)
    assert orch._trigger(base - 1) is None
    orch._started_at = last[1] + 1
    assert orch._trigger(last[1] + 2) is None  # uygulama yeniden başladı: istek açılıştan


def test_rapid_tap_window(tmp_path: Path) -> None:
    _, _, orch = run_fake(tmp_path, MODEL, cfg=config(duration_s=1), capture=FakeCapture())

    def act(number: int, kind: ActionType, target: str = "save", **params: Any) -> Action:
        locator = Locator(resource_id=target, class_name="Button", structural_path="0", bounds=BOUNDS)
        return Action(action_id=f"A{number}", type=kind, target=locator, params=params, origin="stress")

    orch._spans.clear()
    orch._spans.append((10.0, 13.0, act(1, ActionType.RAPID_TAP)))
    orch._spans.append((13.3, 13.4, act(2, ActionType.BACK)))
    assert orch._rapid_tap_at(9.9) is None
    assert orch._rapid_tap_at(11.0) == "A1"
    assert orch._rapid_tap_at(14.0) == "A1"  # sıraya giren istek, sonraki aksiyon başlasa da
    assert orch._rapid_tap_at(18.1) is None

    # Yeni dokunuş kendi isteğini gönderir: hızlı dokunmaya yazılırsa iki ayrı kayıt "çift gönderim" olurdu.
    orch._spans.append((14.5, 14.6, act(3, ActionType.TAP)))
    assert orch._rapid_tap_at(14.2) == "A1"
    assert orch._rapid_tap_at(14.8) is None
    orch._spans.pop()
    orch._started_at = 13.5  # uygulama yeniden başladı
    assert orch._rapid_tap_at(14.0) is None
    assert orch._rapid_tap_at(12.0) == "A1"
    orch._started_at = 0.0

    orch._spans.clear()  # yetenek yok: ardışık tekil dokunuşlar tek hızlı dokunmadır
    for i in range(4):
        orch._spans.append((20.0 + i, 20.1 + i, act(i + 3, ActionType.TAP, rapid_fallback=True)))
    assert {orch._rapid_tap_at(20.5 + i) for i in range(4)} == {"A3"}


def test_flow_event_carries_correlation(tmp_path: Path) -> None:
    capture = FakeCapture(*[([], [])] * 3, ([timed_flow(0.0)], []))
    _, events, _, _ = run(tmp_path, capture)
    [data] = [e.data for e in events if e.kind == "network_flow"]
    assert data["certain"] is True
    assert "triggered_by_action" in data


def test_network_finding_keeps_the_request_as_evidence(tmp_path: Path) -> None:
    """Bulgu kartında isteğin (maskeli) özeti, raporda uç nokta tablosu vardır."""
    run_dir = create_run_dir(tmp_path, "com.t", datetime(2026, 12, 13, tzinfo=UTC))
    run_dir.write_manifest({"started_at": ""})
    bad = timed_flow(0.5, "GET").model_copy(
        update={"status": 500, "resp_body_excerpt": "sqlite3.OperationalError: <x>"}
    )
    capture = FakeCapture(([bad], []))
    capture.summarize = lambda skip_host: {  # type: ignore[method-assign]
        "flows": 1,
        "endpoints": 1,
        "hosts": {},
        "endpoint_table": [
            {"endpoint": "GET https://api.test/x", "calls": 3, "statuses": {"500": 3}, "mean_ms": 12.5}
        ],
    }
    clock = FakeClock()
    driver = NetDriver(capture.calls)
    driver.clock = clock
    emitted: list[dict[str, Any]] = []

    def emit(kind: str, data: dict[str, Any]) -> int:
        emitted.append(data)
        return 0

    collector = EvidenceCollector(EvidenceSection(), run_dir.root, driver, driver.capabilities(), clock, emit)
    event = RunEvent(seq=3, ts=1.0, kind="network_flow", data={"flow": bad.model_dump(mode="json")})
    finding = Finding(
        finding_id="F-0001",
        fingerprint="f",
        rule_id="NET-5XX-002",
        title="t",
        category=FindingCategory.NETWORK,
        severity=Severity.HIGH,
        confidence=Confidence.LIKELY,
        description="d",
        first_seen_seq=3,
    )
    collector.on_finding(finding, (), event, None)
    [item] = emitted
    assert item["ref"]["kind"] == "network_flow"
    stored = json.loads((run_dir.root / item["ref"]["path"]).read_text(encoding="utf-8"))
    assert (stored["flow_id"], stored["status"]) == ("N000001", 500)
    assert "canaries" not in stored  # boş alanlar yazılmaz

    with EventWriter(run_dir.events_path, clock) as writer:
        writer.write("finding", {"new": True, "finding": finding.model_dump(mode="json")})
        writer.write("evidence", item)
        writer.write(
            "run_finished", {"reason": "completed", "network": capture.summarize(lambda host: False)}
        )
    page = render_html(build_report(run_dir), run_dir)
    assert "GET https://api.test/x" in page
    assert "500 ×3" in page
    assert "sqlite3.OperationalError: &lt;x&gt;" in page


def test_mocked_and_undisturbed_runs_say_so(tmp_path: Path) -> None:
    """A14: kayıttan yanıtlanan koşu ve hiçbir yanıtı bozamayan kaos fazı raporda sınırlama olarak yazılır."""
    answered = flow().model_copy(update={"mocked": "recording"})
    missing = flow().model_copy(update={"flow_id": "N000002", "mocked": "missing"})
    result, _, _, notes = run(tmp_path, FakeCapture(([answered, missing], [])))
    assert result.network["offline_mock"] == {"missing": 1, "recording": 1}
    assert any("önceki bir kayıttan verildi (1 istek); kayıtta olmayan 1 istek" in n for n in notes)
    assert not any("Ağ kaosu" in n for n in notes)

    (tmp_path / "chaos").mkdir()
    cfg = config(duration_s=60).model_copy(
        update={"network": NetworkSection(enabled=True, chaos=ChaosConfig(enabled=True))}
    )
    _, _, _, notes = run(tmp_path / "chaos", FakeCapture(([flow()], [])), cfg=cfg)
    assert any("Ağ kaosu fazında hiçbir yanıt bozulamadı" in n for n in notes)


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
