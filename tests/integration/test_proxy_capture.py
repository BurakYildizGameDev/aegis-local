"""A13.1 kabul ölçütleri — gerçek proxy süreci + gerçek backend, cihazsız (ADR 0007).

httpx istemcisi → mitmproxy süreci → AegisTarget backend'i (uvicorn, ayrı thread).
"""

from __future__ import annotations

import datetime as dt
import importlib.util
import ipaddress
import json
import socket
import ssl
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("mitmproxy")
pytest.importorskip("fastapi")

import httpx
import uvicorn
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from typer.testing import CliRunner

from aegis.cli.app import app
from aegis.cli.network import network_oracles
from aegis.core.config import OfflineMockConfig, RunConfig
from aegis.core.errors import ProxyError
from aegis.core.events import RunEvent
from aegis.core.models import Action, ActionType, NetworkMode
from aegis.core.network import FlowSummary
from aegis.core.redaction import redaction_token
from aegis.engine.canary import CanaryFactory, CanaryRegistry
from aegis.network import proxy_manager
from aegis.network.chaos import ChaosRules
from aegis.network.flow_model import read_records
from aegis.network.outputs import write_network_outputs
from aegis.network.proxy_manager import ProxyManager, candidate_ports, port_is_free

from ..unit.oracles.test_a7_oracles import RegCtx

REPO = Path(__file__).resolve().parents[2]
EMAIL, PASSWORD = "demo@aegis.test", "Aegis-2026"
CANARY = "AGC-7f3a91-0042-x9"


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def listening(port: int) -> bool:
    """Yalnızca bağlanarak bakar; `port_is_free` portu bir an açar, başlayan proxy'yle yarışırdı."""
    with socket.socket() as probe:
        return probe.connect_ex(("127.0.0.1", port)) == 0


def wait_for(condition: Callable[[], bool], timeout: float = 15.0) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, "zaman aşımı"
        time.sleep(0.02)


# ---------------------------------------------------------------- ortam
@pytest.fixture(scope="module")
def backend() -> Iterator[str]:
    spec = importlib.util.spec_from_file_location("aegis_backend", REPO / "test-targets/backend/app.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["aegis_backend"] = module
    spec.loader.exec_module(module)
    port = free_port()
    server = uvicorn.Server(uvicorn.Config(module.create_app(test_mode=True), port=port, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    wait_for(lambda: server.started)
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    thread.join(10)


@pytest.fixture(scope="module")
def ca_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Kullanıcının ~/.aegis dizinine dokunulmaz; CA testler arasında paylaşılır."""
    return tmp_path_factory.mktemp("ca")


@pytest.fixture
def start(tmp_path: Path, ca_dir: Path) -> Iterator[Callable[..., ProxyManager]]:
    started: list[ProxyManager] = []

    def make(**kw: Any) -> ProxyManager:
        options = {"port": free_port(), "redaction_patterns": RunConfig().redaction.patterns, **kw}
        manager = ProxyManager(tmp_path / "network", ca_dir=ca_dir, **options)
        manager.start()
        started.append(manager)
        return manager

    yield make
    for manager in started:
        manager.stop()


def test_wireguard_server_runs_next_to_the_proxy(start: Callable[..., ProxyManager], backend: str) -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.bind(("127.0.0.1", 0))
        port = int(probe.getsockname()[1])
        with pytest.raises(ProxyError, match=f"UDP {port}"):  # tünelde yazılı port değiştirilemez
            start(wireguard_port=port)
    manager = start(wireguard_port=port)
    assert manager.spec is not None
    assert manager.spec.mode is NetworkMode.WIREGUARD
    assert not proxy_manager.udp_port_is_free(port)
    with client(manager, backend) as http:  # HTTP proxy de açık (sağlık denetimi bunu kullanır)
        assert http.get("/health").status_code == 200
    assert manager.stop() == "graceful"
    assert "PrivateKey" not in manager.log_path.read_text(encoding="utf-8")


def test_emulator_host_reaches_this_computer(start: Callable[..., ProxyManager], backend: str) -> None:
    """Uygulama `10.0.2.2` kullanır; proxy bilgisayarda çalıştığı için o adrese bağlanamazdı."""
    manager = start(emulator=True)
    with client(manager, backend.replace("127.0.0.1", "10.0.2.2")) as http:
        assert http.get("/health").status_code == 200
    manager.stop()
    assert [f.host for f in manager.drain()[0]] == ["10.0.2.2"]


def client(manager: ProxyManager, base_url: str, **kw: Any) -> httpx.Client:
    assert manager.spec is not None
    proxy = f"http://127.0.0.1:{manager.spec.proxy_port}"
    return httpx.Client(proxy=proxy, base_url=base_url, trust_env=False, timeout=20, **kw)


def collect(manager: ProxyManager, count: int) -> tuple[list[FlowSummary], list[dict[str, Any]]]:
    flows: list[FlowSummary] = []
    notices: list[dict[str, Any]] = []

    def ready() -> bool:
        new_flows, new_notices = manager.drain()
        flows.extend(new_flows)
        notices.extend(new_notices)
        return len(flows) >= count

    wait_for(ready)
    return flows, notices


# ---------------------------------------------------------------- kabul
def test_flows_and_openapi_cover_used_endpoints(start: Callable[..., ProxyManager], backend: str) -> None:
    manager = start(epoch=time.time())
    with client(manager, backend) as http:
        login = http.post("/login", json={"email": EMAIL, "password": PASSWORD})
        token = login.json()["access_token"]
        http.headers["Authorization"] = f"Bearer {token}"
        http.get("/notes")
        http.post("/notes", json={"title": CANARY, "body": "x"})
        for note_id in (1, 2, 3):
            assert http.get(f"/notes/{note_id}").status_code == 200  # 3: başkasının notu (T17)
        http.get("/admin/stats")
        http.get("/search", params={"q": "süt"})
        assert http.get("/search", params={"q": "'"}).status_code == 500
        http.post("/__reset")
        http.get("/health")
    flows, notices = collect(manager, 11)
    assert manager.stop() == "graceful"
    assert notices == []

    # flows.jsonl doğru: sıra, durum, zaman ekseni, maskeleme, canary
    records = list(read_records(manager.flows_path))
    assert [r.summary() for r in records] == flows
    assert [(r.method, r.path, r.status) for r in records] == [
        ("POST", "/login", 200),
        ("GET", "/notes", 200),
        ("POST", "/notes", 201),
        ("GET", "/notes/1", 200),
        ("GET", "/notes/2", 200),
        ("GET", "/notes/3", 200),
        ("GET", "/admin/stats", 200),
        ("GET", "/search", 200),
        ("GET", "/search", 500),
        ("POST", "/__reset", 200),
        ("GET", "/health", 200),
    ]
    assert all(r.ts_response is not None and 0 <= r.ts_request <= r.ts_response < 60 for r in records)
    created = records[2]
    assert [(c.canary, c.part, c.name) for c in created.canaries] == [
        (CANARY, "request_body", "title"),
        (CANARY, "response_body", "title"),
    ]
    assert "sqlite3.OperationalError" in (records[8].resp_body_excerpt or "")

    endpoints = write_network_outputs(manager.network_dir, "AegisTarget", manager.sessions)
    doc = json.loads((manager.network_dir / "openapi.json").read_text(encoding="utf-8"))
    used = {
        (path, method) for path, item in doc["paths"].items() for method in item if method in {"get", "post"}
    }
    assert used == {
        ("/login", "post"),
        ("/notes", "get"),
        ("/notes", "post"),
        ("/notes/{id}", "get"),
        ("/admin/stats", "get"),
        ("/search", "get"),
        ("/__reset", "post"),
        ("/health", "get"),
    }
    assert len(endpoints.endpoints) == 8

    # gerçek token ve parola yalnızca ham kayıtta
    assert (
        manager.sessions.latest("127.0.0.1", int(backend.rsplit(":", 1)[1]))["authorization"].secret == token
    )
    for path in manager.network_dir.iterdir():
        content = path.read_bytes()
        leaked = token.encode() in content or PASSWORD.encode() in content
        assert leaked is (path.name == "flows.mitm"), path.name


def test_killed_proxy_leaves_usable_record(start: Callable[..., ProxyManager], backend: str) -> None:
    manager = start()
    with client(manager, backend) as http:
        http.get("/health")
        collect(manager, 1)
        assert manager._process is not None
        manager._process.kill()
        manager._process.join(10)
        with pytest.raises(httpx.HTTPError):
            http.get("/health")
    _, notices = manager.drain()
    assert [n["name"] for n in notices] == ["proxy_died"]
    assert manager.drain() == ([], [])  # bir kez bildirilir
    manager.watch_strings(("bir-sir",))  # ölü süreçle de güvenli
    assert manager.stop() == "already_dead"
    assert manager.stop() == "already_dead"
    endpoints = write_network_outputs(manager.network_dir, "x", manager.sessions)
    assert [e.path_template for e in endpoints.endpoints] == ["/health"]


# ---------------------------------------------------------------- ağ kaosu (A14, ADR 0033)
def chaos(*effects: dict[str, Any], **match: Any) -> dict[str, Any]:
    rules = [
        {"id": f"t.{effect['type']}", "match": {"probability": 1.0, **match}, "effect": effect}
        for effect in effects
    ]
    return {"chaos_rules": ChaosRules.model_validate({"version": 1, "rules": rules}), "chaos_seed": 5}


def test_chaos_changes_responses_only_while_active(start: Callable[..., ProxyManager], backend: str) -> None:
    manager = start(**chaos({"type": "json_mutation", "op": "drop_random_field"}, path="/health"))
    with client(manager, backend) as http:
        original = http.get("/health").json()
        manager.set_chaos(True)
        wait_for(lambda: http.get("/health").json() != original)  # komut boruyla, biraz sonra ulaşır
        manager.set_chaos(False)
        wait_for(lambda: http.get("/health").json() == original)
        assert all(http.get("/health").json() == original for _ in range(5))
    manager.stop()
    records = list(read_records(manager.flows_path))
    changed = [r for r in records if r.chaos is not None]
    assert changed
    assert records[0].chaos is None
    assert all(r.chaos is None for r in records[-5:])
    note = changed[0].chaos
    assert note is not None
    assert note.rule_id == "t.json_mutation"
    assert note.detail.endswith("alanı silindi")
    assert json.loads(note.original_body_excerpt or "") == original  # sunucunun verdiği
    assert json.loads(changed[0].resp_body_excerpt or "") != original  # uygulamanın gördüğü
    # Çıkarılan API şeması aracın bozduğu yanıttan etkilenmez.
    assert all(r.resp_schema == records[0].resp_schema for r in records)


def test_read_only_answers_writes_without_the_server(
    start: Callable[..., ProxyManager], backend: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    manager = start(read_only=True)
    with client(manager, backend) as http:
        assert http.get("/health").status_code == 200
        assert http.post("/login", json={}).status_code != 403  # yerel sunucu etkilenmez
        blocked = http.post("http://writes.example.com/feedback", content=b"x" * 200_000)
        assert (blocked.status_code, blocked.headers["x-aegis-blocked"]) == (403, "read-only")
    manager.stop()
    record = next(r for r in read_records(manager.flows_path) if r.host == "writes.example.com")
    assert (record.method, record.status) == ("POST", 403)
    assert "write_blocked" in {n["name"] for n in manager.drain()[1]}


def test_chaos_effects_reach_the_client(start: Callable[..., ProxyManager], backend: str) -> None:
    manager = start(
        **chaos(
            {"type": "status", "code": 429, "headers": {"Retry-After": "120"}},
            {"type": "kill_connection"},
            {"type": "delay", "ms": 700},
            {"type": "truncate_body", "keep_ratio": 0.5},
        )
    )
    manager.set_chaos(True)
    time.sleep(0.5)
    seen: dict[str, Any] = {}
    with client(manager, backend) as http:
        for _ in range(4):  # her kural bir kez denenir
            began = time.monotonic()
            try:
                reply = http.get("/health")
            except httpx.HTTPError as exc:
                seen["kill"] = type(exc).__name__
                continue
            if reply.status_code == 429:
                seen["status"] = reply.headers["retry-after"]
            elif time.monotonic() - began > 0.6:
                seen["delay"] = reply.json()
            else:
                seen["truncate"] = reply.content
    assert set(seen) == {"kill", "status", "delay", "truncate"}
    assert seen["status"] == "120"
    manager.stop()
    records = {r.chaos.effect: r for r in read_records(manager.flows_path) if r.chaos is not None}
    assert (records["kill_connection"].status, records["status"].status) == (None, 429)
    assert all(r.chaos is not None and r.chaos.original_status == 200 for r in records.values())
    slow = records["delay"]
    assert slow.ts_response is not None
    assert slow.ts_response - slow.ts_request >= 0.65  # istenen 0,7; Windows saati ~16 ms adımla ilerler
    # Uç nokta haritası sunucunun gerçek durum kodlarını gösterir.
    endpoints = write_network_outputs(manager.network_dir, "x")
    assert [e.statuses for e in endpoints.endpoints] == [{"200": 4}]


def test_token_is_masked_when_the_login_response_is_disrupted(
    start: Callable[..., ProxyManager], backend: str
) -> None:
    """Token yalnızca özgün yanıtta geçer; maskeleyici onu yine öğrenmeli."""
    manager = start(**chaos({"type": "status", "code": 500, "body": "x"}, path="/login"))
    manager.set_chaos(True)
    time.sleep(0.5)
    with client(manager, backend) as http:
        assert http.post("/login", json={"email": EMAIL, "password": PASSWORD}).status_code == 500
        collect(manager, 1)
        (token,) = manager.sessions.secret_values()
        http.get("/search", params={"q": f"not {token}"})
    manager.stop()
    records = list(read_records(manager.flows_path))
    assert records[0].chaos is not None
    text = manager.flows_path.read_text(encoding="utf-8")
    assert len(token) > 10
    assert token not in text
    assert PASSWORD not in text


# ---------------------------------------------------------------- çevrimdışı oynatma (A14, ADR 0033)
@pytest.fixture
def recorded(start: Callable[..., ProxyManager], backend: str, tmp_path: Path) -> Path:
    """Bir koşunun ham kaydı; giriş yanıtı kaosla bozulmuş olsa da özgün yanıt oynatılmalı."""
    manager = start(**chaos({"type": "replace_body", "body": "bozuk"}, path="/login"))
    manager.set_chaos(True)
    time.sleep(0.5)
    with client(manager, backend) as http:
        assert http.post("/login", json={"email": EMAIL, "password": PASSWORD}).text == "bozuk"
        assert http.get("/health").status_code == 200
    manager.stop()
    manager.network_dir.rename(tmp_path / "recorded")  # oynatan koşu kendi dizinine yazar
    return tmp_path / "recorded/flows.mitm"


def test_recording_answers_while_the_backend_is_down(
    recorded: Path, start: Callable[..., ProxyManager], backend: str
) -> None:
    port = int(backend.rsplit(":", 1)[1])
    recorded.write_bytes(recorded.read_bytes()[:-5])  # proxy yazarken öldürülmüş gibi: son akış yarım
    manager = start(mock=OfflineMockConfig(file=str(recorded)), upstream_insecure=True)
    with client(manager, f"http://127.0.0.1:{port}") as http:
        answer = http.post("/login", json={"email": "baska@x.test", "password": "y"})
        assert answer.json()["access_token"]
        assert http.get("/hic-istenmedi").status_code == 502
        assert http.get("/health").status_code == 502  # yarım kalan kayıt
    manager.stop()
    assert [r.mocked for r in read_records(manager.flows_path)] == ["recording", "missing", "missing"]
    endpoints = write_network_outputs(manager.network_dir, "x")
    assert [e.path_template for e in endpoints.endpoints] == ["/login"]


def test_https_recording_needs_no_server(tmp_path: Path, start: Callable[..., ProxyManager]) -> None:
    """Sunucu yokken TLS el sıkışması da proxy'de tamamlanır (`connection_strategy: lazy`)."""
    from mitmproxy.io import FlowWriter
    from mitmproxy.test import tflow, tutils

    closed = free_port()
    path = tmp_path / "flows.mitm"
    with path.open("wb") as fh:
        request = tutils.treq(
            host="127.0.0.1", port=closed, scheme=b"https", authority=b"", path=b"/notes", method=b"GET"
        )
        FlowWriter(fh).add(tflow.tflow(req=request, resp=tutils.tresp(content=b"kayit")))
    manager = start(mock=OfflineMockConfig(file=str(path), on_missing="404"))
    with client(manager, f"https://127.0.0.1:{closed}", verify=False) as http:
        assert http.get("/notes").text == "kayit"
        assert http.get("/baska").status_code == 404
    manager.stop()


def test_chaos_also_works_on_recorded_answers(
    recorded: Path, start: Callable[..., ProxyManager], backend: str
) -> None:
    rules = chaos({"type": "json_mutation", "op": "null_field"}, path="/health")
    manager = start(mock=OfflineMockConfig(file=str(recorded)), **rules)
    manager.set_chaos(True)
    time.sleep(0.5)
    with client(manager, backend) as http:
        assert None in http.get("/health").json().values()
    manager.stop()
    record = next(read_records(manager.flows_path))
    assert (record.mocked, record.chaos is not None) == ("recording", True)


def test_unusable_recording_stops_the_proxy(tmp_path: Path) -> None:
    path = tmp_path / "flows.mitm"
    path.write_bytes(b"")
    manager = ProxyManager(
        tmp_path / "network", port=free_port(), ca_dir=tmp_path / "ca", mock=OfflineMockConfig(file=str(path))
    )
    with pytest.raises(ProxyError, match="oynatılacak yanıt yok"):
        manager.start()


# ---------------------------------------------------------------- yaşam döngüsü
def test_busy_port_moves_to_next(start: Callable[..., ProxyManager]) -> None:
    with socket.socket() as other:
        other.bind(("0.0.0.0", 0))  # joker adreste dinleyen başka bir program
        other.listen()
        busy = int(other.getsockname()[1])
        assert not port_is_free(busy)
        manager = start(port=busy)
        assert manager.spec is not None
        assert manager.spec.proxy_port != busy
        assert manager.alive


def test_port_lost_between_check_and_bind(
    start: Callable[..., ProxyManager], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Boş görünen port proxy açılana kadar dolarsa sıradakine geçilir."""
    with socket.socket() as other:
        other.bind(("127.0.0.1", 0))
        other.listen()
        busy, spare = int(other.getsockname()[1]), free_port()
        monkeypatch.setattr(proxy_manager, "candidate_ports", lambda _first: iter([busy, spare]))
        manager = start(port=busy)
        assert manager.spec is not None
        assert manager.spec.proxy_port == spare


def test_candidate_ports_fall_back_to_os(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(proxy_manager, "port_is_free", lambda _port: False)
    ports = list(candidate_ports(65530))
    assert len(ports) == 1
    assert 0 < ports[0] < 65536


def test_startup_failure_is_reported(tmp_path: Path) -> None:
    """CA dizini bozuksa port denemeden, nedeniyle birlikte hata verilir."""
    ca = tmp_path / "ca"
    ca.mkdir()
    (ca / "mitmproxy-ca.pem").write_text("bozuk", encoding="utf-8")
    manager = ProxyManager(tmp_path / "network", port=free_port(), ca_dir=ca)
    with pytest.raises(ProxyError, match=r"proxy başlatılamadı: .*PEM"):
        manager.start()
    assert not manager.alive


def test_second_start_is_rejected(start: Callable[..., ProxyManager]) -> None:
    manager = start()
    with pytest.raises(ProxyError, match="zaten"):
        manager.start()


def test_missing_packages(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(proxy_manager, "network_available", lambda: False)
    with pytest.raises(ProxyError, match="--extra network"):
        ProxyManager(tmp_path / "network").start()


def test_unresponsive_proxy_is_terminated(start: Callable[..., ProxyManager]) -> None:
    manager = start()
    assert manager.stop(terminate_after_s=0) == "terminated"
    assert not manager.alive
    assert manager.drain() == ([], [])  # aracın kendi kapatması ölüm sayılmaz


def test_proxy_exits_when_parent_dies(tmp_path: Path, ca_dir: Path) -> None:
    """Ana süreç öldürülürse (temizlik çalışmadan) portu tutan sahipsiz proxy kalmamalı."""
    script = tmp_path / "parent.py"
    script.write_text(
        "import sys, time\n"
        "from pathlib import Path\n"
        "from aegis.network.proxy_manager import ProxyManager\n"
        "if __name__ == '__main__':\n"
        "    m = ProxyManager(Path(sys.argv[1]), port=int(sys.argv[2]), ca_dir=Path(sys.argv[3]))\n"
        "    print(m.start().proxy_port, flush=True)\n"
        "    time.sleep(60)\n",
        encoding="utf-8",
    )
    parent = subprocess.Popen(
        [sys.executable, str(script), str(tmp_path / "network"), str(free_port()), str(ca_dir)],
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert parent.stdout is not None
        port = int(parent.stdout.readline())
        assert not port_is_free(port)
    finally:
        parent.kill()
        parent.wait(10)
    wait_for(lambda: port_is_free(port))


def test_large_backlog_does_not_block_shutdown(start: Callable[..., ProxyManager], backend: str) -> None:
    """Ana süreç uzun süre drain() çağırmasa da (boru dolar) trafik akar ve kapanışta kayıt kaybolmaz."""
    manager = start()
    body = {"email": "x" * 3500, "password": "y"}
    with client(manager, backend) as http:
        for _ in range(60):
            assert http.post("/login", json=body).status_code == 401
    assert manager.stop() == "graceful"
    flows, _ = manager.drain()
    assert len(flows) == 60
    assert len(list(read_records(manager.flows_path))) == 60


def test_watched_secret_is_masked_and_located(start: Callable[..., ProxyManager], backend: str) -> None:
    manager = start()
    secret = "Uzun ve gizli 7"
    with client(manager, backend) as http:
        http.get("/health")
        collect(manager, 1)
        manager.watch_strings((secret, CANARY))
        time.sleep(0.5)  # ileti boruyla gider; koşuda izleme girdiden çok önce gönderilir
        http.get("/search", params={"q": secret})
    flows, _ = collect(manager, 1)
    parts = {(c.canary, c.part, c.name) for c in flows[0].canaries}
    assert (redaction_token(secret), "request_url", "q") in parts
    assert (redaction_token(secret), "response_body", "query") in parts
    assert secret not in manager.flows_path.read_text(encoding="utf-8")


def test_oracles_on_real_traffic(start: Callable[..., ProxyManager], backend: str) -> None:
    """T06, T09, X11, X12: backend'in hataları proxy'nin ürettiği maskeli akışlardan bulunur."""
    quote, tag = "aegis'\"", "<img src=x onerror=alert(1)>"
    typed = [
        Action(action_id=f"A{i}", type=ActionType.INPUT_TEXT, payload=p, payload_id=pid, origin="fuzzer")
        for i, (p, pid) in enumerate([(quote, "sqli.unbalanced"), (tag, "xss.basic")])
    ]
    manager = start()
    with client(manager, backend) as http:
        token = http.post("/login", json={"email": EMAIL, "password": PASSWORD}).json()["access_token"]
        auth = {"Authorization": f"Bearer {token}"}
        for _ in range(3):
            http.post("/notes", json={"title": "aynı", "body": "x"}, headers=auth)
        http.get("/search", params={"q": quote})
        http.get("/search", params={"q": "normal"})
        http.get("/search/page", params={"q": tag})
        http.get("/search/page", params={"q": "normal"})
    flows, _ = collect(manager, 8)
    ctx = RegCtx(CanaryRegistry(CanaryFactory("abcdef")), typed)
    found: dict[str, list[str]] = {}
    for oracle in network_oracles():
        for seq, flow in enumerate(flows, 1):
            data = {"flow": flow.model_dump(mode="json"), "owner": "app", "certain": True}
            if flow.method == "POST" and flow.path == "/notes":
                data["rapid_tap_action"] = "A9"
            event = RunEvent(seq=seq, ts=1.0, kind="network_flow", data=data)
            for candidate in oracle.on_event(ctx, event):
                found.setdefault(candidate.rule_id, []).append(str(candidate.extra))
                assert PASSWORD not in candidate.model_dump_json()
                assert token not in candidate.model_dump_json()
    assert {rule: len(items) for rule, items in found.items()} == {
        "NET-CLEAR-002": 4,  # giriş + `Authorization` taşıyan üç istek
        "NET-DUP-001": 1,
        "NET-5XX-002": 1,
        "NET-REFL-001": 1,
    }
    assert "sqli.unbalanced" in found["NET-5XX-002"][0]


def test_unreachable_upstream_is_recorded(start: Callable[..., ProxyManager]) -> None:
    manager = start(keep_raw=False)
    with client(manager, f"http://127.0.0.1:{free_port()}") as http:
        assert http.get("/x").status_code == 502  # yanıtı proxy üretir, sunucu değil
    flows, _ = collect(manager, 1)
    assert flows[0].status is None
    assert flows[0].error
    assert not manager.raw_flows_path.exists()


# ---------------------------------------------------------------- HTTPS
@pytest.fixture(scope="module")
def https_server(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    """Kendi imzalı sertifikalı geliştirme sunucusu."""
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "localhost")])
    now = dt.datetime.now(dt.UTC)
    names = [x509.DNSName("localhost"), x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(days=1))
        .not_valid_after(now + dt.timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName(names), critical=False)
        .sign(key, hashes.SHA256())
    )
    pem = tmp_path_factory.mktemp("tls") / "server.pem"
    pem.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
        )
        + cert.public_bytes(serialization.Encoding.PEM)
    )

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            body = b'{"secure": true}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_: object) -> None:
            return

    class Server(HTTPServer):
        def handle_error(self, *_: object) -> None:  # reddedilen el sıkışmalar beklenen durum
            return

    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(pem)
    server = Server(("127.0.0.1", 0), Handler)
    server.socket = context.wrap_socket(server.socket, server_side=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"https://localhost:{server.server_address[1]}"
    server.shutdown()


def trusting(manager: ProxyManager) -> ssl.SSLContext:
    assert manager.spec is not None
    assert manager.spec.ca_cert_path is not None
    return ssl.create_default_context(cafile=str(manager.spec.ca_cert_path))


def test_https_is_decrypted_when_ca_is_trusted(start: Callable[..., ProxyManager], https_server: str) -> None:
    manager = start(upstream_insecure=True)
    with client(manager, https_server, verify=trusting(manager)) as http:
        assert http.get("/a/1").json() == {"secure": True}
    flows, notices = collect(manager, 1)
    assert (flows[0].scheme, flows[0].host, flows[0].path) == ("https", "localhost", "/a/1")
    assert flows[0].resp_body_excerpt == '{"secure":true}'
    assert notices == []


def test_rejected_ca_becomes_notice(start: Callable[..., ProxyManager], https_server: str) -> None:
    manager = start(upstream_insecure=True)
    with client(manager, https_server) as http, pytest.raises(httpx.ConnectError):
        http.get("/")
    notices: list[dict[str, Any]] = []

    def seen() -> bool:
        notices.extend(manager.drain()[1])
        return bool(notices)

    wait_for(seen)
    assert (notices[0]["name"], notices[0]["host"]) == ("tls_failed_client", "localhost")
    assert notices[0]["confirmed"]

    # Adres artık çözülmeden geçer: istemci gerçek sunucunun sertifikasını görür, ağı çalışmaya devam eder.
    with client(manager, https_server, verify=False) as http:
        answer = http.get("/gizli")
        assert answer.json() == {"secure": True}
    assert manager.stop() == "graceful"
    assert manager.drain()[0] == []  # içerik kayda girmez


def test_untrusted_upstream_is_reported(start: Callable[..., ProxyManager], https_server: str) -> None:
    """Varsayılan olarak sunucu sertifikası doğrulanır; hata sessizce 502'ye dönüşmez."""
    manager = start()
    with client(manager, https_server, verify=trusting(manager)) as http:
        assert http.get("/").status_code == 502
    flows, notices = collect(manager, 1)
    assert [n["name"] for n in notices] == ["tls_failed_server"]
    assert flows[0].status is None
    assert flows[0].tls_error


# ---------------------------------------------------------------- CLI
def test_net_record_cli(tmp_path: Path, ca_dir: Path, backend: str) -> None:
    port = free_port()
    failures: list[BaseException] = []

    def traffic() -> None:
        try:
            wait_for(lambda: listening(port), 30)
            url = f"http://127.0.0.1:{port}"
            with httpx.Client(proxy=url, base_url=backend, trust_env=False, timeout=20) as http:
                http.post("/login", json={"email": EMAIL, "password": PASSWORD})
                http.get("/notes/7")
        except BaseException as exc:
            failures.append(exc)

    thread = threading.Thread(target=traffic)
    thread.start()
    args = [
        "net",
        "record",
        "--port",
        str(port),
        "--duration",
        "4",
        "--out",
        str(tmp_path),
        "--ca-dir",
        str(ca_dir),
    ]
    result = CliRunner().invoke(app, args)
    thread.join(30)
    assert failures == []
    assert result.exit_code == 0, result.output
    assert "/notes/{id}" in result.output
    assert PASSWORD not in result.output
    run_dir = next(tmp_path.iterdir())
    events = [json.loads(x) for x in (run_dir / "events.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [e["kind"] for e in events] == [
        "run_started",
        "technical",
        "network_flow",
        "network_flow",
        "technical",
        "run_finished",
    ]
    flow = FlowSummary.model_validate(events[2]["data"]["flow"])
    assert abs(flow.ts_request - events[2]["ts"]) < 5  # akış ve olay aynı zaman ekseninde
    assert events[-1]["data"]["network"]["endpoints"] == 2

    assert CliRunner().invoke(app, ["report", str(run_dir)]).exit_code == 0
    report = json.loads((run_dir / "report.json").read_text(encoding="utf-8"))
    assert report["summary"]["network_flows"] == 2
    assert report["network"]["https_status"] == "HTTPS akışı yok"
    assert not any("erken bitti" in note or "kapalıydı" in note for note in report["limitations"])


def test_net_record_reports_dead_proxy(tmp_path: Path, ca_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    original = ProxyManager.start

    def start_and_die(self: ProxyManager) -> Any:
        spec = original(self)
        assert self._process is not None
        self._process.kill()
        self._process.join(10)
        return spec

    monkeypatch.setattr(ProxyManager, "start", start_and_die)
    args = ["net", "record", "--port", str(free_port()), "--out", str(tmp_path), "--ca-dir", str(ca_dir)]
    result = CliRunner().invoke(app, args)
    assert result.exit_code == 2, result.output
    assert "ağ yakalama kesildi" in result.output
    run_dir = next(tmp_path.iterdir())
    assert (run_dir / "network" / "openapi.json").is_file()
    CliRunner().invoke(app, ["report", str(run_dir)])
    report = json.loads((run_dir / "report.json").read_text(encoding="utf-8"))
    assert any(note.startswith("Ağ yakalama kesildi (t=") for note in report["limitations"])


def test_net_record_without_packages(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("aegis.cli.commands.net.network_available", lambda: False)
    result = CliRunner().invoke(app, ["net", "record", "--out", str(tmp_path / "r")])
    assert result.exit_code == 2
    assert "--extra network" in result.output
    assert not (tmp_path / "r").exists()
