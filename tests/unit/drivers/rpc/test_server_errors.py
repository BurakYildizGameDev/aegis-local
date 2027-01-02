"""RPC sunucusunun hatalı ileti ve kopma davranışları."""

from __future__ import annotations

import hashlib
import socket
import struct
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from aegis.core.clock import FakeClock
from aegis.core.models import SCHEMA_VERSION
from aegis.drivers.fake.app_model import FakeAppModel
from aegis.drivers.fake.driver import FakeDriver
from aegis.drivers.rpc.protocol import PROTOCOL_VERSION, ErrorCode, decode_body, encode_frame, request
from aegis.drivers.rpc.server import RpcDriverServer

TOKEN = "q" * 32


@pytest.fixture
def server_pair(tmp_path: Path) -> Iterator[tuple[RpcDriverServer, int]]:
    """Kısa ömürlü yerel sunucu başlatır."""
    model = FakeAppModel.model_validate({"app_id": "test.rpc", "start": "home", "screens": {"home": {}}})
    server = RpcDriverServer(
        FakeDriver(model, FakeClock()), TOKEN, share_dir=tmp_path / "share", work_dir=tmp_path / "work"
    )
    thread = server.serve_in_thread()
    try:
        yield server, server.port
    finally:
        server.shutdown()
        thread.join(timeout=1)


def _read_frame(sock: socket.socket) -> dict[str, object]:
    """Bir yanıt çerçevesini okur."""
    header = _recv_exact(sock, 4)
    length = struct.unpack(">I", header)[0]
    return decode_body(_recv_exact(sock, length))


def _recv_exact(sock: socket.socket, size: int) -> bytes:
    """İstenen bayt sayısını alır."""
    chunks = bytearray()
    while len(chunks) < size:
        chunks.extend(sock.recv(size - len(chunks)))
    return bytes(chunks)


def _hello(sock: socket.socket) -> None:
    """Geçerli protokol el sıkışması yapar."""
    sock.sendall(
        encode_frame(
            request(
                1,
                "hello",
                {
                    "token": TOKEN,
                    "protocol_version": PROTOCOL_VERSION,
                    "schema_version": SCHEMA_VERSION,
                    "tool_version": "test",
                },
            )
        )
    )
    assert "result" in _read_frame(sock)


def test_invalid_params_return_error_and_connection_remains_usable(
    server_pair: tuple[RpcDriverServer, int],
) -> None:
    """Bozuk çağrı hata döndürür; aynı bağlantı sonraki geçerli çağrıyı işler."""
    _, port = server_pair
    with socket.create_connection(("127.0.0.1", port), timeout=1) as sock:
        sock.settimeout(1)
        _hello(sock)
        sock.sendall(encode_frame(request(2, "capabilities", {"unexpected": True})))
        bad = _read_frame(sock)
        assert bad["id"] == 2
        assert bad["error"]["code"] == int(ErrorCode.INVALID_PARAMS)  # type: ignore[index]
        sock.sendall(encode_frame(request(3, "capabilities", {})))
        good = _read_frame(sock)
        assert good["id"] == 3
        assert "result" in good


def test_malformed_json_closes_connection_without_unhandled_server_failure(
    server_pair: tuple[RpcDriverServer, int],
) -> None:
    """Geçersiz JSON protokol hatası döndürüp bağlantıyı kapatır."""
    _, port = server_pair
    with socket.create_connection(("127.0.0.1", port), timeout=1) as sock:
        sock.settimeout(1)
        sock.sendall(struct.pack(">I", 1) + b"{")
        result = _read_frame(sock)
        assert result["id"] is None
        assert result["error"]["code"] == int(ErrorCode.PARSE_ERROR)  # type: ignore[index]
        assert sock.recv(1) == b""


def test_screenshot_name_cannot_escape_share_directory(
    server_pair: tuple[RpcDriverServer, int],
    tmp_path: Path,
) -> None:
    """Kaçış içeren ekran görüntüsü adı paylaşım klasörü dışına yazmaz."""
    _, port = server_pair
    outside = tmp_path / "escape.png"
    with socket.create_connection(("127.0.0.1", port), timeout=1) as sock:
        sock.settimeout(1)
        _hello(sock)
        sock.sendall(encode_frame(request(2, "capture_screenshot", {"name": "../escape.png"})))
        result = _read_frame(sock)
        assert result["error"]["code"] == int(ErrorCode.INVALID_PARAMS)  # type: ignore[index]
    assert not outside.exists()


def test_disconnect_discards_partial_upload(
    server_pair: tuple[RpcDriverServer, int],
) -> None:
    """İstemci koptuğunda tamamlanmamış yükleme ve geçici dosya silinir."""
    server, port = server_pair
    with socket.create_connection(("127.0.0.1", port), timeout=1) as sock:
        sock.settimeout(1)
        _hello(sock)
        content = b"partial"
        sock.sendall(
            encode_frame(
                request(
                    2,
                    "file_write_begin",
                    {"name": "draft.bin", "size": 100, "sha256": hashlib.sha256(content).hexdigest()},
                )
            )
        )
        _read_frame(sock)
        sock.sendall(
            encode_frame(
                request(
                    3,
                    "file_write_chunk",
                    {"file_id": next(iter(server._uploads)), "data_b64": "cGFydGlhbA=="},
                )
            )
        )
        _read_frame(sock)
    deadline = time.monotonic() + 1
    while list(server.work_dir.iterdir()) and time.monotonic() < deadline:
        time.sleep(0.01)
    assert list(server.work_dir.iterdir()) == []
