"""mitmproxy eklentisi: internete giden yazma isteklerini sunucuya ulaştırmaz (`network.read_only`).

Araç düğmelere basar: form ve geri bildirim gönderen düğmeler de bunlardandır. Bu kipte yalnız GET, HEAD ve
OPTIONS geçer; diğer istekler ve WebSocket proxy'de 403 ile yanıtlanır. HTTP olmayan bağlantıda uygulamanın
yolladığı baytlar atılır. İçi görülemeyen TLS bağlantısını kayıt eklentisi bu kipte sunucuya geçirmez.
Bu bilgisayar ve yerel ağdaki sunucular ile cihazın sistem servisleri kapsam dışıdır.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from mitmproxy import http, tcp, udp

from aegis.core.network import is_local_host, is_system_host, is_tool_host

READS = frozenset({"GET", "HEAD", "OPTIONS"})
# Proxy bundan büyük gövdeyi sunucuya akıtmaya başlar (`stream_large_bodies`); akış başlayınca durdurulamaz.
MAX_BODY = 1024 * 1024


def is_outside(host: str) -> bool:
    return not (is_local_host(host) or is_system_host(host) or is_tool_host(host))


class ReadOnlyAddon:
    def __init__(self, send: Callable[[str, Any], None]) -> None:
        self._send = send
        self._told: set[str] = set()

    def requestheaders(self, flow: http.HTTPFlow) -> None:
        """Gövdesi büyük ya da boyu bilinmeyen istek daha başlarken kesilir."""
        if _blocked(flow) and not _small_body(flow.request):
            self._tell(flow.request.pretty_host, flow.request.method)
            flow.kill()  # type: ignore[no-untyped-call]

    def request(self, flow: http.HTTPFlow) -> None:
        if flow.response is None and _blocked(flow):
            flow.response = http.Response.make(403, b"", {"x-aegis-blocked": "read-only"})
            self._tell(flow.request.pretty_host, flow.request.method)

    def tcp_message(self, flow: tcp.TCPFlow) -> None:
        self._drop(flow, "TCP")

    def udp_message(self, flow: udp.UDPFlow) -> None:
        self._drop(flow, "UDP")

    def _drop(self, flow: tcp.TCPFlow | udp.UDPFlow, kind: str) -> None:
        address = flow.server_conn.address
        host = flow.client_conn.sni or (str(address[0]) if address else "")
        if flow.messages[-1].from_client and is_outside(host):
            flow.messages[-1].content = b""
            self._tell(host, kind)

    def _tell(self, host: str, method: str) -> None:
        if host not in self._told:
            self._told.add(host)
            self._send("notice", {"name": "write_blocked", "host": host, "method": method})


def _blocked(flow: http.HTTPFlow) -> bool:
    request = flow.request
    writes = request.method.upper() not in READS or "websocket" in request.headers.get("upgrade", "").lower()
    return writes and is_outside(request.pretty_host)


def _small_body(request: http.Request) -> bool:
    length = request.headers.get("content-length")
    if length is not None:
        return length.isdigit() and int(length) <= MAX_BODY
    return not request.is_http2 and not request.is_http3 and "transfer-encoding" not in request.headers
