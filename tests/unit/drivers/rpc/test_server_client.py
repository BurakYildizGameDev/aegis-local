"""RPC taşıma katmanının temel uçtan uca denetimleri."""

from __future__ import annotations

import hashlib
import socket
import struct
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from aegis.core.clock import FakeClock
from aegis.core.config import RunConfig
from aegis.core.errors import DeviceUnavailable, DriverTimeout, InstallFailed
from aegis.core.models import EntryPoints, Platform, TargetSpec
from aegis.drivers.fake.app_model import FakeAppModel
from aegis.drivers.fake.driver import FakeDriver
from aegis.drivers.rpc.client import RpcDriverClient
from aegis.drivers.rpc.protocol import (
    PROTOCOL_VERSION,
    ErrorCode,
    RpcError,
    decode_body,
    encode_frame,
    request,
)
from aegis.drivers.rpc.server import RpcDriverServer


@pytest.fixture
def rpc_pair(tmp_path: Path) -> Iterator[tuple[RpcDriverServer, RpcDriverClient]]:
    model = FakeAppModel.model_validate({"app_id": "test.rpc", "start": "home", "screens": {"home": {}}})
    server = RpcDriverServer(FakeDriver(model, FakeClock()), "t" * 32, work_dir=tmp_path)
    port = server.start()
    thread = server.serve_in_thread()
    client = RpcDriverClient("127.0.0.1", port, "t" * 32, timeout_s=1)
    yield server, client
    client.close()
    server.shutdown()
    thread.join(timeout=1)


def test_handshake_and_driver_call(rpc_pair: tuple[RpcDriverServer, RpcDriverClient]) -> None:
    _, client = rpc_pair
    welcome = client.connect()
    assert welcome.platform.value == "fake"
    assert client.capabilities()
    assert client.get_screen().screen_hash


def test_configure_builds_driver_and_updates_client(tmp_path: Path) -> None:
    model = _model()
    built: list[tuple[RunConfig, int, str]] = []

    class AndroidLike(FakeDriver):
        platform = Platform.ANDROID

    threads: list[str] = []

    def factory(config: RunConfig, seed: int, run_id: str, _artifact: Path | None) -> FakeDriver:
        built.append((config, seed, run_id))
        threads.append(threading.current_thread().name)
        return AndroidLike(model, FakeClock())

    server = RpcDriverServer(
        None,
        "t" * 32,
        work_dir=tmp_path,
        driver_factory=factory,
        platform=Platform.ANDROID,
    )
    server.start()
    thread = server.serve_in_thread()
    client = RpcDriverClient("127.0.0.1", server.port, "t" * 32, timeout_s=1)
    config = RunConfig()
    try:
        welcome = client.connect()
        assert welcome.platform is Platform.ANDROID
        assert not welcome.capabilities
        client.configure(config, 17, "run-17")
        assert built == [(config, 17, "run-17")]
        # cihaz seçimi ve emülatör açılışı uzun sürebilir: sürücü işçi thread'inde, configure'ın üst süresiyle
        assert threads[0].startswith("aegis-rpc-driver")
        assert client.platform is Platform.ANDROID
        assert client.capabilities()
    finally:
        client.close()
        server.shutdown()
        thread.join(timeout=1)


def test_configure_validates_and_replaces_driver(tmp_path: Path) -> None:
    first = FakeDriver(_model(), FakeClock())
    torn_down: list[bool] = []
    first.teardown = lambda: torn_down.append(True)  # type: ignore[method-assign]
    server = RpcDriverServer(
        first,
        "t" * 32,
        work_dir=tmp_path,
        driver_factory=lambda _config, _seed, _run_id, _artifact: FakeDriver(_model(), FakeClock()),
        platform=Platform.FAKE,
    )
    server.start()
    thread = server.serve_in_thread()
    client = RpcDriverClient("127.0.0.1", server.port, "t" * 32, timeout_s=1)
    try:
        client.connect()
        with pytest.raises(RpcError) as invalid:
            client._call("configure", {"config": {"unexpected": True}, "master_seed": 1, "run_id": "id"})
        assert invalid.value.code is ErrorCode.INVALID_PARAMS
        client.configure(RunConfig(), 1, "one")
        client.configure(RunConfig(), 2, "two")
        assert torn_down == [True]
    finally:
        client.close()
        server.shutdown()
        thread.join(timeout=1)


def test_driver_call_before_configure_is_rejected(tmp_path: Path) -> None:
    server = RpcDriverServer(
        None,
        "t" * 32,
        work_dir=tmp_path,
        driver_factory=lambda _config, _seed, _run_id, _artifact: FakeDriver(_model(), FakeClock()),
        platform=Platform.ANDROID,
    )
    server.start()
    thread = server.serve_in_thread()
    client = RpcDriverClient("127.0.0.1", server.port, "t" * 32, timeout_s=1)
    try:
        client.connect()
        with pytest.raises(RpcError) as caught:
            client.get_screen()
        assert caught.value.code is ErrorCode.INVALID_REQUEST
        assert str(caught.value) == "önce configure"
    finally:
        client.close()
        server.shutdown()
        thread.join(timeout=1)


def test_wrong_token_is_rejected(rpc_pair: tuple[RpcDriverServer, RpcDriverClient]) -> None:
    server, _ = rpc_pair
    client = RpcDriverClient("127.0.0.1", server.port, "x" * 32, timeout_s=1)
    with pytest.raises(RpcError, match="token"):
        client.connect()
    client.close()


def test_second_client_receives_busy(rpc_pair: tuple[RpcDriverServer, RpcDriverClient]) -> None:
    server, first = rpc_pair
    server.takeover_wait_s = 0.1
    first.connect()
    sock = socket.create_connection(("127.0.0.1", server.port), timeout=1)
    sock.settimeout(1)
    try:
        header = sock.recv(4)
        length = struct.unpack(">I", header)[0]
        response = decode_body(sock.recv(length))
        assert response["error"]["code"] == int(ErrorCode.BUSY)
    finally:
        sock.close()


def test_shutdown_makes_calls_unavailable(rpc_pair: tuple[RpcDriverServer, RpcDriverClient]) -> None:
    server, client = rpc_pair
    client.connect()
    client.close()
    server.shutdown()
    with pytest.raises(DeviceUnavailable):
        client.get_screen()


def test_older_protocol_is_rejected(rpc_pair: tuple[RpcDriverServer, RpcDriverClient]) -> None:
    server, _ = rpc_pair
    sock = socket.create_connection(("127.0.0.1", server.port), timeout=1)
    sock.settimeout(1)
    try:
        message = request(
            1,
            "hello",
            {
                "token": "t" * 32,
                "protocol_version": PROTOCOL_VERSION - 1,
                "schema_version": "2.0",
                "tool_version": "test",
            },
        )
        sock.sendall(encode_frame(message))
        length = struct.unpack(">I", sock.recv(4))[0]
        result = decode_body(sock.recv(length))
        assert result["error"]["code"] == int(ErrorCode.VERSION_MISMATCH)
    finally:
        sock.close()


def test_call_before_handshake_is_rejected(rpc_pair: tuple[RpcDriverServer, RpcDriverClient]) -> None:
    server, _ = rpc_pair
    sock = socket.create_connection(("127.0.0.1", server.port), timeout=1)
    sock.settimeout(1)
    try:
        sock.sendall(encode_frame(request(1, "get_screen", {})))
        length = struct.unpack(">I", sock.recv(4))[0]
        result = decode_body(sock.recv(length))
        assert result["error"]["code"] == int(ErrorCode.UNAUTHORIZED)
    finally:
        sock.close()


def test_oversized_frame_is_rejected(tmp_path: Path) -> None:
    model = FakeAppModel.model_validate({"app_id": "test.rpc", "start": "home", "screens": {"home": {}}})
    server = RpcDriverServer(
        FakeDriver(model, FakeClock()), "t" * 32, work_dir=tmp_path, max_message_bytes=128
    )
    server.start()
    thread = server.serve_in_thread()
    sock = socket.create_connection(("127.0.0.1", server.port), timeout=1)
    sock.settimeout(1)
    try:
        sock.sendall(struct.pack(">I", 129))
        length = struct.unpack(">I", sock.recv(4))[0]
        result = decode_body(sock.recv(length))
        assert result["id"] is None
        assert result["error"]["code"] == int(ErrorCode.MESSAGE_TOO_LARGE)
    finally:
        sock.close()
        server.shutdown()
        thread.join(timeout=1)


def test_driver_exceptions_keep_their_types(
    rpc_pair: tuple[RpcDriverServer, RpcDriverClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    server, client = rpc_pair
    monkeypatch.setattr(server.driver, "preflight", lambda: (_ for _ in ()).throw(DeviceUnavailable("yok")))
    client.connect()
    with pytest.raises(DeviceUnavailable):
        client.preflight()
    monkeypatch.setattr(
        server.driver,
        "preflight",
        lambda: (_ for _ in ()).throw(InstallFailed("kurulum", "7")),
    )
    with pytest.raises(InstallFailed) as caught:
        client.preflight()
    assert caught.value.code == "7"


def test_driver_timeout_and_busy_driver(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    model = FakeAppModel.model_validate({"app_id": "test.rpc", "start": "home", "screens": {"home": {}}})
    driver = FakeDriver(model, FakeClock())
    call_started = threading.Event()
    finish_call = threading.Event()

    def slow_preflight() -> None:
        call_started.set()
        finish_call.wait(timeout=2)

    monkeypatch.setattr(driver, "preflight", slow_preflight)
    server = RpcDriverServer(driver, "t" * 32, work_dir=tmp_path, call_timeout_s=0.01)
    server.start()
    thread = server.serve_in_thread()
    client = RpcDriverClient("127.0.0.1", server.port, "t" * 32, timeout_s=1)
    try:
        client.connect()
        with pytest.raises(DriverTimeout):
            client.preflight()
        assert call_started.wait(timeout=1)
        with pytest.raises(DriverTimeout):
            client.preflight()
    finally:
        finish_call.set()
        client.close()
        server.shutdown()
        thread.join(timeout=1)


def test_screenshot_without_shared_directory(
    rpc_pair: tuple[RpcDriverServer, RpcDriverClient], tmp_path: Path
) -> None:
    _, client = rpc_pair
    client.connect()
    destination = tmp_path / "received.png"
    client.capture_screenshot(destination)
    assert destination.read_bytes().startswith(b"\x89PNG")


def test_screenshot_with_shared_directory(tmp_path: Path) -> None:
    model = FakeAppModel.model_validate({"app_id": "test.rpc", "start": "home", "screens": {"home": {}}})
    shared = tmp_path / "shared"
    shared.mkdir()
    server = RpcDriverServer(
        FakeDriver(model, FakeClock()), "t" * 32, share_dir=shared, work_dir=tmp_path / "work"
    )
    server.start()
    thread = server.serve_in_thread()
    client = RpcDriverClient("127.0.0.1", server.port, "t" * 32, timeout_s=1, share_dir=shared)
    try:
        client.connect()
        destination = tmp_path / "copy.png"
        client.capture_screenshot(destination)
        assert destination.read_bytes() == (shared / "screens" / destination.name).read_bytes()
    finally:
        client.close()
        server.shutdown()
        thread.join(timeout=1)


def test_upload_checks_sha256(rpc_pair: tuple[RpcDriverServer, RpcDriverClient]) -> None:
    _, client = rpc_pair
    client.connect()
    ref = client._call(
        "file_write_begin",
        {"name": "artifact.yaml", "size": 3, "sha256": hashlib.sha256(b"bad").hexdigest()},
    )
    client._call(
        "file_write_chunk",
        {"file_id": ref.file_id, "data_b64": "eWVz"},
    )
    with pytest.raises(RpcError, match="SHA-256"):
        client._call("file_write_end", {"file_id": ref.file_id})


def test_setup_uploads_artifact(rpc_pair: tuple[RpcDriverServer, RpcDriverClient], tmp_path: Path) -> None:
    _, client = rpc_pair
    client.connect()
    artifact = tmp_path / "model.yaml"
    artifact.write_text("app_id: test.rpc", encoding="utf-8")
    result = client.setup(
        TargetSpec(artifact_path=artifact, platform=Platform.FAKE),
        None,
    )
    assert result.app_id == "test.rpc"


def test_setup_rejects_path_traversal(rpc_pair: tuple[RpcDriverServer, RpcDriverClient]) -> None:
    _, client = rpc_pair
    client.connect()
    with pytest.raises(RpcError):
        client._call("setup", {"artifact": "../x", "platform": "fake"})


def test_client_reconnects_after_socket_close(rpc_pair: tuple[RpcDriverServer, RpcDriverClient]) -> None:
    _, client = rpc_pair
    client.connect()
    client.close()
    time.sleep(0.05)
    assert client.get_screen().screen_hash


# ---------------------------------------------------------------- inceleme düzeltmeleri (W1)
def _model() -> FakeAppModel:
    return FakeAppModel.model_validate({"app_id": "test.rpc", "start": "home", "screens": {"home": {}}})


def _drop_connection(server: RpcDriverServer) -> None:
    """Ağ kopması: sunucu bağlantıyı istemciye haber vermeden kapatır."""
    deadline = time.monotonic() + 1
    while server._client is None and time.monotonic() < deadline:
        time.sleep(0.01)
    assert server._client is not None
    server._client.shutdown(socket.SHUT_RDWR)
    while server._client is not None and time.monotonic() < deadline:
        time.sleep(0.01)


def test_state_changing_call_is_not_repeated_after_a_drop(
    rpc_pair: tuple[RpcDriverServer, RpcDriverClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Kopmada dokunma/başlatma yinelenmez (iki kez yapılabilirdi); sonraki çağrı yeniden bağlanır."""
    server, client = rpc_pair
    launched: list[int] = []
    monkeypatch.setattr(server.driver, "launch", lambda: launched.append(1))
    client.connect()
    _drop_connection(server)
    with pytest.raises(DeviceUnavailable):
        client.launch()
    assert launched == []
    client.launch()  # yeniden bağlanıp yeni çağrıyı yapar
    assert launched == [1]


def test_read_only_call_is_retried_after_a_drop(rpc_pair: tuple[RpcDriverServer, RpcDriverClient]) -> None:
    server, client = rpc_pair
    client.connect()
    _drop_connection(server)
    assert client.get_screen().screen_hash


def test_reconnect_right_after_close_is_not_busy(rpc_pair: tuple[RpcDriverServer, RpcDriverClient]) -> None:
    """İstemci kapanır kapanmaz yeniden bağlanırsa sunucu eski bağlantının yerini boşaltana dek bekler."""
    _, client = rpc_pair
    for _ in range(5):
        client.connect()
        client.close()
    assert client.connect().platform is Platform.FAKE


def test_idle_connection_frees_the_slot(tmp_path: Path) -> None:
    server = RpcDriverServer(
        FakeDriver(_model(), FakeClock()),
        "t" * 32,
        work_dir=tmp_path,
        idle_timeout_s=0.2,
        takeover_wait_s=1.0,
    )
    server.start()
    thread = server.serve_in_thread()
    silent = RpcDriverClient("127.0.0.1", server.port, "t" * 32, timeout_s=1)
    other = RpcDriverClient("127.0.0.1", server.port, "t" * 32, timeout_s=3)
    try:
        silent.connect()  # sessiz kalan (kopmuş) istemci
        assert other.connect().platform is Platform.FAKE
    finally:
        silent.close()
        other.close()
        server.shutdown()
        thread.join(timeout=1)


def test_upload_cannot_exceed_declared_size(
    rpc_pair: tuple[RpcDriverServer, RpcDriverClient], tmp_path: Path
) -> None:
    server, client = rpc_pair
    client.connect()
    ref = client._call("file_write_begin", {"name": "a.apk", "size": 2, "sha256": "0" * 64})
    with pytest.raises(RpcError, match="boyut"):
        client._call("file_write_chunk", {"file_id": ref.file_id, "data_b64": "eWVz"})  # 3 bayt
    assert not (server.work_dir / ref.file_id).exists()
    with pytest.raises(RpcError):
        client._call("file_write_end", {"file_id": ref.file_id})


def test_platform_comes_from_the_agent_per_instance(tmp_path: Path) -> None:
    class AndroidLike(FakeDriver):
        platform = Platform.ANDROID

    server = RpcDriverServer(AndroidLike(_model(), FakeClock()), "t" * 32, work_dir=tmp_path)
    server.start()
    thread = server.serve_in_thread()
    client = RpcDriverClient("127.0.0.1", server.port, "t" * 32, timeout_s=1)
    try:
        client.connect()
        assert client.platform is Platform.ANDROID
        assert RpcDriverClient.platform is Platform.FAKE  # sınıf değişmez: başka istemcileri etkilemez
    finally:
        client.close()
        server.shutdown()
        thread.join(timeout=1)


def test_slow_methods_get_longer_timeouts() -> None:
    from aegis.drivers.rpc.protocol import CLIENT_MARGIN_S, DEFAULT_CALL_TIMEOUT_S, call_timeout_s

    assert call_timeout_s("get_screen") == DEFAULT_CALL_TIMEOUT_S
    assert call_timeout_s("setup") > call_timeout_s("reset_app_state") > DEFAULT_CALL_TIMEOUT_S
    client = RpcDriverClient("127.0.0.1", 1, "t" * 32)
    assert client._timeout("setup") == call_timeout_s("setup") + CLIENT_MARGIN_S


def test_agent_clock_follows_the_client_time_base(tmp_path: Path) -> None:
    """Ajanın monotonik saati başka bir makinenin açılışından sayar; sürücünün zaman damgaları istemcinin
    zaman tabanına el sıkışmada eşitlenir (ADR 0040, karar 8)."""
    from aegis.drivers.rpc.server import AgentClock

    agent_clock = AgentClock()
    server = RpcDriverServer(
        FakeDriver(_model(), agent_clock), "t" * 32, work_dir=tmp_path, clock=agent_clock
    )
    server.start()
    thread = server.serve_in_thread()
    engine_clock = FakeClock(start=1_000_000.0)  # motorun saati: ajanınkinden çok farklı bir taban
    client = RpcDriverClient("127.0.0.1", server.port, "t" * 32, timeout_s=2, clock=engine_clock)
    try:
        client.connect()
        assert abs(agent_clock.now() - 1_000_000.0) < 1.0
        assert abs(client.get_screen().captured_at - 1_000_000.0) < 1.0
    finally:
        client.close()
        server.shutdown()
        thread.join(timeout=1)


def test_uploaded_artifact_keeps_its_extension(
    rpc_pair: tuple[RpcDriverServer, RpcDriverClient], tmp_path: Path
) -> None:
    """adb install uzantısız dosyayı reddeder: yüklenen yapı dosyası ajanda .apk uzantısıyla durur."""
    server, client = rpc_pair
    client.connect()
    apk = tmp_path / "app-debug.apk"
    apk.write_bytes(b"apk")
    file_id = client._put_artifact(apk)
    stored = server._files[file_id]
    assert stored.suffix == ".apk"
    assert stored.parent == server.work_dir
    assert stored.read_bytes() == b"apk"


def test_folder_artifact_is_sent_whole(
    rpc_pair: tuple[RpcDriverServer, RpcDriverClient], tmp_path: Path
) -> None:
    """(W11) Taşınabilir Windows uygulaması klasördür; paylaşılan klasör yokken istemci onu dosya gibi okumaya
    çalışıp PermissionError ile düşüyordu."""
    server, client = rpc_pair
    client.connect()
    app = tmp_path / "Not Uygulaması"
    (app / "dil").mkdir(parents=True)
    (app / "boş").mkdir()
    (app / "App.exe").write_bytes(b"MZ")
    (app / "dil" / "türkçe.txt").write_text("ğ", encoding="utf-8")
    file_id = client._put_artifact(app)
    stored = server._files[file_id]
    assert stored.parent == server.work_dir
    assert (stored / "App.exe").read_bytes() == b"MZ"
    assert (stored / "dil" / "türkçe.txt").read_text(encoding="utf-8") == "ğ"
    assert (stored / "boş").is_dir()
    assert not list(server.work_dir.glob("*.zip"))
    client._call("file_release", {"file_id": file_id})
    assert not stored.exists()


def test_folder_upload_must_be_a_zip(rpc_pair: tuple[RpcDriverServer, RpcDriverClient]) -> None:
    server, client = rpc_pair
    client.connect()
    digest = hashlib.sha256(b"yes").hexdigest()
    begin = {"name": "klasor.zip", "size": 3, "sha256": digest, "folder": True}
    ref = client._call("file_write_begin", begin)
    client._call("file_write_chunk", {"file_id": ref.file_id, "data_b64": "eWVz"})
    with pytest.raises(RpcError, match="açılamadı"):
        client._call("file_write_end", {"file_id": ref.file_id})
    assert not list(server.work_dir.glob("*.zip"))


def test_artifact_name_with_spaces_is_accepted(
    rpc_pair: tuple[RpcDriverServer, RpcDriverClient], tmp_path: Path
) -> None:
    server, client = rpc_pair
    client.connect()
    exe = tmp_path / "Not Defteri ğ.exe"
    exe.write_bytes(b"MZ")
    assert server._files[client._put_artifact(exe)].suffix == ".exe"


def test_shared_folder_artifact_is_resolved(tmp_path: Path) -> None:
    """(W11) Paylaşılan klasördeki uygulama klasörü "paylaşım klasörü dışında" diye reddediliyordu."""
    app = tmp_path / "ortak" / "uygulama"
    app.mkdir(parents=True)
    server = RpcDriverServer(
        FakeDriver(_model(), FakeClock()), "t" * 32, share_dir=tmp_path / "ortak", work_dir=tmp_path / "work"
    )
    assert server._resolve_artifact("uygulama") == app.resolve()


def test_configure_sends_the_artifact_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """GitHub ajan turu: sürücü yetenekleri APK'ya bağlı (debuggable → depolama) ve motor onları setup'tan
    önce okur; yapı dosyası configure'da fabrikaya ulaşır, setup aynı dosyayı yeniden yüklemez."""
    seen: list[Path | None] = []

    def factory(_config: RunConfig, _seed: int, _run_id: str, artifact: Path | None) -> FakeDriver:
        seen.append(artifact)
        return FakeDriver(_model(), FakeClock())

    server = RpcDriverServer(
        None, "t" * 32, work_dir=tmp_path / "ajan", driver_factory=factory, platform=Platform.ANDROID
    )
    server.start()
    thread = server.serve_in_thread()
    client = RpcDriverClient("127.0.0.1", server.port, "t" * 32, timeout_s=2)
    apk = tmp_path / "app.apk"
    apk.write_bytes(b"apk")
    calls: list[str] = []
    real = client._call
    monkeypatch.setattr(
        client, "_call", lambda method, params=None: calls.append(method) or real(method, params)
    )
    try:
        client.connect()
        client.configure(RunConfig(), 1, "run-1", apk)
        [artifact] = seen
        assert artifact is not None
        assert artifact.suffix == ".apk"
        assert artifact.read_bytes() == b"apk"
        client.setup(TargetSpec(artifact_path=apk, platform=Platform.FAKE), None)
        assert calls.count("file_write_begin") == 1
    finally:
        client.close()
        server.shutdown()
        thread.join(timeout=1)


def test_shut_down_agent_accepts_no_new_connection(
    rpc_pair: tuple[RpcDriverServer, RpcDriverClient],
) -> None:
    """Kapanan ajan dinlemeyi bırakır: yeni bağlantı kurulamaz ya da hemen kapanır. Kabul edilip bekletilirse
    (Linux'ta accept() uyanmadıysa) recv zaman aşımına düşer ve test başarısız olur."""
    server, client = rpc_pair
    client.connect()
    port = server.port
    server.shutdown()
    try:
        conn = socket.create_connection(("127.0.0.1", port), timeout=1)
    except OSError:
        return
    with conn:
        conn.settimeout(1)
        try:
            data = conn.recv(1)
        except ConnectionError:
            return
        assert data == b""


def test_entry_points_roundtrip_over_rpc(
    rpc_pair: tuple[RpcDriverServer, RpcDriverClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    """`entry_points()` çağrısı RPC üzerinden uçtan uca `EntryPoints` modelini taşır (W8)."""
    server, client = rpc_pair
    client.connect()
    assert client.entry_points() == EntryPoints()

    expected = EntryPoints(
        schemes=("aegisnotes",),
        file_types=(".aegisnote",),
        commands={
            "aegisnotes": r'"C:\App\AegisNotes.exe" --url "%1"',
            ".aegisnote": r'"C:\App\AegisNotes.exe" "%1"',
        },
    )
    monkeypatch.setattr(server.driver, "entry_points", lambda: expected)
    assert client.entry_points() == expected
