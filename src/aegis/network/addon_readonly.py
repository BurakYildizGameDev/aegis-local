"""mitmproxy eklentisi: internete giden yazma isteklerini sunucuya ulaştırmaz (`network.read_only`).

Araç düğmelere basar: "geri bildirim gönder" de bunlardan biridir. Kör turda bir uygulamanın geliştiricisine
79 hata raporu gitti. Bu kipte POST, PUT, PATCH ve DELETE proxy'de 403 ile yanıtlanır; okuma istekleri geçer.
Bu bilgisayar ve yerel ağdaki sunucular ile cihazın sistem servisleri kapsam dışıdır.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from mitmproxy import http

from aegis.core.network import is_local_host, is_system_host, is_tool_host

WRITES = frozenset({"POST", "PUT", "PATCH", "DELETE"})


class ReadOnlyAddon:
    def __init__(self, send: Callable[[str, Any], None]) -> None:
        self._send = send
        self._told: set[str] = set()

    def requestheaders(self, flow: http.HTTPFlow) -> None:
        if _blocked(flow):
            flow.request.stream = False  # büyük gövde de parça parça sunucuya akmasın

    def request(self, flow: http.HTTPFlow) -> None:
        if flow.response is not None or not _blocked(flow):
            return
        flow.response = http.Response.make(403, b"", {"x-aegis-blocked": "read-only"})
        host = flow.request.pretty_host
        if host not in self._told:
            self._told.add(host)
            self._send("notice", {"name": "write_blocked", "host": host, "method": flow.request.method})


def _blocked(flow: http.HTTPFlow) -> bool:
    host = flow.request.pretty_host
    outside = not (is_local_host(host) or is_system_host(host) or is_tool_host(host))
    return outside and flow.request.method.upper() in WRITES
