"""mitmproxy eklentisi süreç başlatmadan, mitmproxy'nin kendi test akışlarıyla (A13.1, ADR 0007)."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

pytest.importorskip("mitmproxy")

from mitmproxy import http
from mitmproxy.io import FlowReader
from mitmproxy.test import tflow

from aegis.core.network import FlowSummary
from aegis.core.redaction import redaction_token
from aegis.network.addon_recorder import RawLog, RecorderAddon
from aegis.network.masking import FlowMasker
from aegis.network.proxy_process import HEALTH_HOST

EPOCH = 946681200.0  # tflow akışları bu andan 0–3 sn sonradır
TOKEN = "tok-abcdefgh-123"


class Harness:
    def __init__(self, root: Path, raw_log: RawLog | None = None) -> None:
        self.sent: list[tuple[str, Any]] = []
        self.path = root / "flows.jsonl"
        self.addon = RecorderAddon(
            self.path,
            FlowMasker(),
            lambda kind, data: self.sent.append((kind, data)),
            epoch=EPOCH,
            health_token="saglik",
            raw_log=raw_log,
        )

    def play(self, flow: http.HTTPFlow) -> http.HTTPFlow:
        self.addon.requestheaders(flow)
        self.addon.request(flow)
        if flow.error:
            self.addon.error(flow)
        elif flow.response:
            self.addon.responseheaders(flow)
            self.addon.response(flow)
        return flow

    def lines(self) -> list[dict[str, Any]]:
        return [json.loads(line) for line in self.path.read_text(encoding="utf-8").splitlines()]

    def notices(self) -> list[dict[str, Any]]:
        return [data for kind, data in self.sent if kind == "notice"]


@pytest.fixture
def harness(tmp_path: Path) -> Harness:
    return Harness(tmp_path)


def json_flow(body: dict[str, Any] | None = None, **headers: str) -> http.HTTPFlow:
    flow = tflow.tflow(resp=True)
    flow.request.headers.update(headers)
    if body is not None:
        assert flow.response is not None
        flow.response.headers["content-type"] = "application/json"
        flow.response.text = json.dumps(body)
    return flow


def test_flow_is_written_and_sent(harness: Harness) -> None:
    harness.play(json_flow({"access_token": TOKEN}, authorization=f"Bearer {TOKEN}"))
    line = harness.lines()[0]
    assert line["flow_id"] == "N000001"
    assert line["ts_request"] == 0.0
    assert line["status"] == 200
    assert TOKEN not in harness.path.read_text(encoding="utf-8")
    kind, (summary, credentials) = harness.sent[0]
    assert kind == "flow"
    assert isinstance(summary, FlowSummary)
    assert {c.value for c in credentials} == {f"Bearer {TOKEN}", TOKEN}


def test_learned_token_masks_later_flows(harness: Harness) -> None:
    harness.play(json_flow({"access_token": TOKEN}))
    later = tflow.tflow(resp=True)
    later.request.path = f"/ws/{TOKEN}"
    harness.play(later)
    assert harness.lines()[1]["path"] == f"/ws/{redaction_token(TOKEN)}"


def test_ordinary_cookie_does_not_hide_later_text(harness: Harness) -> None:
    harness.play(json_flow(cookie="consent=accepted; sid=9f8e7d6c5b4a"))
    harness.play(json_flow({"state": "accepted", "echo": "9f8e7d6c5b4a"}))
    assert "accepted" not in harness.lines()[0]["req_headers"]["cookie"]  # çerez değerleri yine maskeli
    excerpt = json.loads(harness.lines()[1]["resp_body_excerpt"])
    assert excerpt == {"state": "accepted", "echo": redaction_token("9f8e7d6c5b4a")}


def test_health_request_is_answered_and_not_recorded(harness: Harness) -> None:
    flow = tflow.tflow()
    flow.request.host = HEALTH_HOST
    harness.play(flow)
    assert flow.response is not None
    assert flow.response.text == "saglik"
    assert harness.sent == []
    assert harness.lines() == []


def test_requests_and_responses_are_not_modified(harness: Harness) -> None:
    flow = json_flow({"password": "Aegis-2026"}, authorization=f"Bearer {TOKEN}")
    before = flow.get_state()
    harness.play(flow)
    after = flow.get_state()
    assert (after["request"], after["response"]) == (before["request"], before["response"])


def test_connection_error_is_recorded(harness: Harness) -> None:
    harness.play(tflow.tflow(err=True))
    line = harness.lines()[0]
    assert line["error"] == "error"
    assert "status" not in line


def test_response_then_error_is_recorded_once(harness: Harness) -> None:
    flow = harness.play(tflow.tflow(resp=True))
    harness.addon.error(flow)
    assert len(harness.lines()) == 1


@pytest.mark.parametrize(
    ("content_type", "streamed"),
    [("text/event-stream", True), ("Video/mp4", True), ("application/json", False), ("", False)],
)
def test_endless_responses_are_streamed(harness: Harness, content_type: str, streamed: bool) -> None:
    flow = tflow.tflow(resp=True)
    assert flow.response is not None
    flow.response.headers["content-type"] = content_type
    harness.addon.responseheaders(flow)
    assert bool(flow.response.stream) is streamed


def test_streamed_body_uses_content_length(harness: Harness) -> None:
    flow = tflow.tflow(resp=True)
    assert flow.response is not None
    flow.response.raw_content = None
    flow.response.headers["content-length"] = "7000000"
    harness.play(flow)
    assert harness.lines()[0]["resp_body_size"] == 7_000_000


def test_unfinished_requests_are_flushed_on_shutdown(harness: Harness) -> None:
    harness.play(tflow.tflow())
    assert harness.lines() == []
    harness.addon.done()
    assert "tamamlanmamıştı" in harness.lines()[0]["error"]


def test_one_bad_flow_does_not_stop_recording(harness: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(*_: object) -> None:
        raise RuntimeError("beklenmedik")

    with monkeypatch.context() as patch:
        patch.setattr("aegis.network.addon_recorder.build_record", broken)
        harness.play(tflow.tflow(resp=True))
    harness.play(tflow.tflow(resp=True))
    assert harness.notices() == [
        {"name": "flow_record_failed", "flow_id": "N000001", "error": "RuntimeError"}
    ]
    assert [line["flow_id"] for line in harness.lines()] == ["N000002"]


UNTRUSTED = "The client does not trust the proxy's certificate for api.test"
HUNG_UP = (  # mitmproxy'nin iletisinin tamamı: "does not trust" burada da geçer ama ret değildir
    "The client disconnected during the handshake. If this happens consistently for api.test, "
    "this may indicate that the client does not trust the proxy's certificate."
)


def tls(conn_id: str, error: str | None = None, sni: str | None = None) -> Any:
    return SimpleNamespace(
        conn=SimpleNamespace(id=conn_id, sni=sni, error=error),
        context=SimpleNamespace(server=SimpleNamespace(id=f"s-{conn_id}", address=("10.0.0.1", 443))),
        client_hello=SimpleNamespace(sni=sni),
        ignore_connection=False,
    )


def test_emulator_alias_connects_to_this_computer(harness: Harness) -> None:
    def connect(host: str) -> Any:
        data = tls("c", UNTRUSTED)
        server = data.context.server
        server.address = (host, 8443)
        harness.addon.server_connect(SimpleNamespace(server=server))
        return data

    assert connect("10.0.2.2").context.server.address == ("10.0.2.2", 8443)  # gerçek cihaz: LAN adresi
    harness.addon.emulator = True
    assert connect("10.0.0.7").context.server.address == ("10.0.0.7", 8443)
    data = connect("10.0.2.2")
    assert data.context.server.address == ("127.0.0.1", 8443)
    harness.addon.tls_failed_client(data)
    assert [(n["host"], n["port"]) for n in harness.notices()] == [("10.0.2.2", 8443)]


def passed_through(harness: Harness, sni: str) -> bool:
    hello = tls("yeni", sni=sni)
    harness.addon.tls_clienthello(hello)
    return bool(hello.ignore_connection)


def test_tls_failures_become_notices(harness: Harness) -> None:
    harness.addon.tls_failed_client(tls("c", UNTRUSTED, "api.test"))
    flow = tflow.tflow(err=True)
    harness.addon.tls_failed_server(tls(flow.server_conn.id, "self-signed"))
    harness.play(flow)
    assert harness.notices() == [
        {
            "name": "tls_failed_client",
            "host": "api.test",
            "port": 443,
            "error": UNTRUSTED,
            "confirmed": True,
            "passthrough": True,
        },
        {"name": "tls_failed_server", "host": "10.0.0.1", "port": 443, "error": "self-signed"},
    ]
    assert harness.lines()[0]["tls_error"] == "self-signed"


def test_rejecting_host_is_passed_through_afterwards(harness: Harness) -> None:
    """İçeriği görülemeyen adresin ağı da kesilmesin: sonraki bağlantılar çözülmeden geçer."""
    assert not passed_through(harness, "api.test")
    harness.addon.tls_failed_client(tls("c", UNTRUSTED, "api.test"))
    assert passed_through(harness, "api.test")
    assert not passed_through(harness, "diger.test")


def test_read_only_never_passes_unseen_traffic_to_the_internet(harness: Harness) -> None:
    """Çözülemeyen bağlantı yazma isteği taşıyabilir; yerel sunucununki geçer."""
    harness.addon.read_only = True
    for host in ("api.example.com", "10.0.0.7"):
        harness.addon.tls_failed_client(tls("c", UNTRUSTED, host))
    assert not passed_through(harness, "api.example.com")
    assert passed_through(harness, "10.0.0.7")
    assert [n["passthrough"] for n in harness.notices()] == [False, True]


def test_broken_handshake_counts_only_when_repeated(harness: Harness) -> None:
    """El sıkışırken durdurulan uygulama CA'yı reddetmiş sayılmaz."""
    harness.addon.tls_failed_client(tls("c1", HUNG_UP, "api.test"))
    assert not passed_through(harness, "api.test")
    harness.addon.tls_failed_client(tls("c2", HUNG_UP, "api.test"))
    assert passed_through(harness, "api.test")
    assert [n["confirmed"] for n in harness.notices()] == [False, True]


def test_host_trusted_by_one_client_keeps_being_decrypted(harness: Harness) -> None:
    """Adrese hem uygulama (güvenir) hem sistem (güvenmez) bağlanabilir: uygulamanınki görülür."""
    harness.addon.tls_established_client(tls("c1", sni="api.test"))
    for conn_id in ("c2", "c3"):
        harness.addon.tls_failed_client(tls(conn_id, HUNG_UP, "api.test"))
    harness.addon.tls_failed_client(tls("c4", UNTRUSTED, "api.test"))
    assert not passed_through(harness, "api.test")
    assert [n["confirmed"] for n in harness.notices()] == [False, False, True]


def test_raw_log_rotation_is_bounded(tmp_path: Path) -> None:
    raw_log = RawLog(tmp_path / "flows.mitm", max_bytes=1, keep=2)
    harness = Harness(tmp_path, raw_log)
    ids = [harness.play(tflow.tflow(resp=True)).id for _ in range(5)]
    harness.addon.done()

    def stored(name: str) -> list[str]:
        with (tmp_path / name).open("rb") as fh:
            return [flow.id for flow in FlowReader(fh).stream()]

    assert sorted(p.name for p in tmp_path.glob("*.mitm")) == ["flows.1.mitm", "flows.2.mitm", "flows.mitm"]
    assert [stored("flows.mitm"), stored("flows.1.mitm"), stored("flows.2.mitm")] == [[i] for i in ids[:1:-1]]
    assert harness.notices()[-1] == {"name": "flow_log_rotated", "rotations": 4, "keep": 2}
    assert len(harness.lines()) == 5  # özetler kaybolmaz


def test_raw_log_part_stays_under_the_limit(tmp_path: Path) -> None:
    """Ölçülen hata: 5 MB'lık sınırda 11,7 MB'lık yanıt yarı dolu parçaya eklendi, parça 12 MB oldu."""

    def sized(kib: int) -> http.HTTPFlow:
        flow = tflow.tflow(resp=True)
        assert flow.response is not None
        flow.response.content = b"x" * kib * 1024
        return flow

    limit = 100 * 1024
    raw_log = RawLog(tmp_path / "flows.mitm", max_bytes=limit, keep=9)
    rotated = [raw_log.add(sized(kib)) for kib in (40, 40, 40, 300, 40)]
    raw_log.close()
    assert rotated == [False, False, True, True, True]
    sizes = [raw_log.part(number).stat().st_size for number in range(3, -1, -1)]
    # Sınırdan büyük tek akış bölünmez, ama kendi parçasında tek başınadır.
    assert [size <= limit for size in sizes] == [True, True, False, True]
    with raw_log.part(1).open("rb") as fh:
        assert len(list(FlowReader(fh).stream())) == 1
