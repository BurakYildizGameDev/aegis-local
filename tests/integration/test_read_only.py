"""`network.read_only` gerçek mitmproxy ile: gövde ne boyda olursa olsun sunucuya bir şey ulaşmaz.

Birim testi yetmez: mitmproxy 5 MB'ı aşan gövdeyi eklentinin kararından sonra sunucuya akıtmaya başlıyordu.
Sunucu bu bilgisayardadır; test boyunca "dışarıda" sayılır, internete çıkılmaz.
"""

from __future__ import annotations

import asyncio
import socket
import threading
from collections.abc import AsyncIterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

pytest.importorskip("mitmproxy")

import httpx
from mitmproxy import options
from mitmproxy.tools.dump import DumpMaster

from aegis.network import addon_readonly
from aegis.network.proxy_process import STREAM_LARGE_BODIES

BIG = 6 * 1024 * 1024


async def _chunks() -> AsyncIterator[bytes]:
    for _ in range(6):
        yield b"x" * (BIG // 6)


async def _send(confdir: Path, target: str) -> None:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = int(probe.getsockname()[1])
    master = DumpMaster(
        options.Options(listen_host="127.0.0.1", listen_port=port, confdir=str(confdir)),
        with_termlog=False,
        with_dumper=False,
    )
    master.options.update(stream_large_bodies=STREAM_LARGE_BODIES)
    master.addons.add(addon_readonly.ReadOnlyAddon(lambda *_: None))
    running = asyncio.create_task(master.run())
    try:
        async with httpx.AsyncClient(proxy=f"http://127.0.0.1:{port}", timeout=3) as http:
            for _ in range(100):
                try:
                    assert (await http.get(f"{target}/okuma")).status_code == 200
                    break
                except httpx.ConnectError:  # proxy daha dinlemiyor
                    await asyncio.sleep(0.05)
            assert (await http.post(f"{target}/kucuk", content=b"x")).status_code == 403
            for body in (b"x" * BIG, _chunks()):
                with pytest.raises(httpx.TransportError):
                    await http.post(f"{target}/buyuk", content=body)
    finally:
        master.shutdown()
        await running


def test_no_write_reaches_the_server_whatever_its_size(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(addon_readonly, "is_local_host", lambda _: False)
    seen: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            seen.append(f"GET {self.path}")
            self.send_response(200)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_POST(self) -> None:
            seen.append(f"POST {self.path}")

        def log_message(self, *_: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        asyncio.run(_send(tmp_path, f"http://127.0.0.1:{server.server_port}"))
    finally:
        server.shutdown()
        server.server_close()
    assert seen == ["GET /okuma"]
