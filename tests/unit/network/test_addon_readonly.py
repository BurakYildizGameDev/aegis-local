"""`network.read_only`: araç başkasının sunucusunda kayıt oluşturmasın."""

from __future__ import annotations

from typing import Any

import pytest

pytest.importorskip("mitmproxy")

from mitmproxy.test import tflow, tutils

from aegis.network.addon_readonly import ReadOnlyAddon


def run(addon: ReadOnlyAddon, method: str, host: str) -> Any:
    flow = tflow.tflow(req=tutils.treq(method=method.encode(), host=host, headers=()))
    flow.request.stream = True
    addon.requestheaders(flow)
    addon.request(flow)
    return flow


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
def test_writes_to_the_internet_never_leave_and_are_told_once_per_host(method: str) -> None:
    sent: list[tuple[str, Any]] = []
    addon = ReadOnlyAddon(lambda kind, data: sent.append((kind, data)))
    for _ in range(2):
        flow = run(addon, method, "api.example.com")
        assert flow.response.status_code == 403
        assert flow.request.stream is False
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
    assert flow.request.stream is True
    assert sent == []
