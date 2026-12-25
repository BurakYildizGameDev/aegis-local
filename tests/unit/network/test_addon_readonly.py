"""`network.read_only`: araç başkasının sunucusunda kayıt oluşturmasın."""

from __future__ import annotations

from typing import Any

import pytest

pytest.importorskip("mitmproxy")

from mitmproxy.test import tflow, tutils

from aegis.network.addon_readonly import ReadOnlyAddon


def run(addon: ReadOnlyAddon, method: str, host: str, **headers: str) -> Any:
    pairs = tuple((k.replace("_", "-").encode(), v.encode()) for k, v in headers.items())
    flow = tflow.tflow(req=tutils.treq(method=method.encode(), host=host, headers=pairs))
    addon.requestheaders(flow)
    if flow.error is None:
        addon.request(flow)
    return flow


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE", "MKCOL"])
def test_writes_to_the_internet_never_leave_and_are_told_once_per_host(method: str) -> None:
    sent: list[tuple[str, Any]] = []
    addon = ReadOnlyAddon(lambda kind, data: sent.append((kind, data)))
    for _ in range(2):
        flow = run(addon, method, "api.example.com")
        assert flow.response.status_code == 403
    assert sent == [("notice", {"name": "write_blocked", "host": "api.example.com", "method": method})]


@pytest.mark.parametrize(
    ("method", "host"),
    [
        ("GET", "api.example.com"),
        ("HEAD", "api.example.com"),
        ("POST", "10.0.2.2"),
        ("POST", "127.0.0.1"),
        ("POST", "connectivitycheck.gstatic.com"),
    ],
)
def test_reads_local_servers_and_system_services_pass(method: str, host: str) -> None:
    sent: list[tuple[str, Any]] = []
    flow = run(ReadOnlyAddon(lambda kind, data: sent.append((kind, data))), method, host)
    assert flow.response is None
    assert flow.error is None
    assert sent == []


@pytest.mark.parametrize(
    "headers", [{"content_length": "6000000"}, {"transfer_encoding": "chunked"}, {"content_length": "x"}]
)
def test_body_the_proxy_would_stream_is_cut_at_the_start(headers: dict[str, str]) -> None:
    sent: list[tuple[str, Any]] = []
    flow = run(
        ReadOnlyAddon(lambda kind, data: sent.append((kind, data))), "POST", "api.example.com", **headers
    )
    assert flow.error is not None
    assert flow.response is None
    assert [data["name"] for _, data in sent] == ["write_blocked"]


def test_websocket_is_refused() -> None:
    addon = ReadOnlyAddon(lambda *_: None)
    assert run(addon, "GET", "api.example.com", upgrade="websocket").response.status_code == 403
    assert run(addon, "GET", "10.0.2.2", upgrade="websocket").response is None


@pytest.mark.parametrize(("host", "kept"), [("chat.example.com", b""), ("10.0.2.2", b"hello")])
def test_bytes_the_app_sends_outside_http_are_dropped(host: str, kept: bytes) -> None:
    addon = ReadOnlyAddon(lambda *_: None)
    for flow, hook in ((tflow.ttcpflow(), addon.tcp_message), (tflow.tudpflow(), addon.udp_message)):
        flow.client_conn.sni = host
        flow.messages = flow.messages[:1]
        assert flow.messages[0].from_client
        flow.messages[0].content = b"hello"
        hook(flow)
        assert flow.messages[0].content == kept
