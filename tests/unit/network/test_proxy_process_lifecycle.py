"""Proxy alt sürecinin yaşam döngüsü birim testleri (sahte süreç ve boru ile)."""

from __future__ import annotations

import http.client
import logging
import queue
import signal
import sys
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from multiprocessing.connection import Connection
from pathlib import Path
from typing import Any, cast

import pytest

from aegis.core.errors import ProxyError
from aegis.core.models import NetworkMode
from aegis.core.network import FlowSummary
from aegis.core.redaction import redaction_token
from aegis.network import proxy_manager, proxy_process
from aegis.network.masking import FlowMasker
from aegis.network.proxy_manager import (
    CA_CERT_NAME,
    KILL_AFTER_S,
    LOOPBACK,
    READY_TIMEOUT_S,
    TERMINATE_AFTER_S,
    ProxyManager,
)
from aegis.network.proxy_process import HEALTH_HOST, ProxySpec, proxy_main

_EOF = object()


class _FakeClock:
    """Bekleme testlerini gerçek uyku olmadan anında ilerleten saat."""

    def __init__(self, start: float = 1000.0) -> None:
        self.now = start

    def monotonic(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += max(seconds, 1e-6)


class _FakeChannel:
    """İş parçacığı güvenli, referans sayılı bellek içi tek yönlü boru."""

    def __init__(self) -> None:
        self._queue: queue.SimpleQueue[Any] = queue.SimpleQueue()
        self._lock = threading.Lock()
        self._writers = 1
        self._readers = 1
        self._on_send: Callable[[Any], None] | None = None

    def set_on_send(self, callback: Callable[[Any], None]) -> None:
        with self._lock:
            self._on_send = callback

    def dup_writer(self) -> _FakeWriter:
        with self._lock:
            self._writers += 1
        return _FakeWriter(self)

    def dup_reader(self) -> _FakeReader:
        with self._lock:
            self._readers += 1
        return _FakeReader(self)

    def send(self, item: Any) -> None:
        with self._lock:
            if self._readers <= 0:
                raise BrokenPipeError("boru okuyucusu kapalı")
            self._queue.put(item)
            callback = self._on_send
        if callback is not None:
            callback(item)

    def close_writer(self) -> None:
        with self._lock:
            self._writers -= 1
            if self._writers == 0:
                self._queue.put(_EOF)

    def close_reader(self) -> None:
        with self._lock:
            self._readers -= 1

    def has_data_or_eof(self) -> bool:
        return not self._queue.empty()

    def recv(self, timeout: float | None = None) -> Any:
        item = self._queue.get(block=True, timeout=timeout)
        if item is _EOF:
            self._queue.put(_EOF)
            raise EOFError
        return item


class _FakeReader:
    """`multiprocessing.connection.Connection` okuyucu ucunun bellek içi karşılığı."""

    def __init__(self, channel: _FakeChannel) -> None:
        self._channel = channel
        self.closed = False

    def poll(self, timeout: float = 0.0) -> bool:
        if self.closed:
            raise OSError("boru kapalı")
        _ = timeout
        return self._channel.has_data_or_eof()

    def recv(self, timeout: float | None = None) -> Any:
        if self.closed:
            raise OSError("boru kapalı")
        return self._channel.recv(timeout=timeout)

    def close(self) -> None:
        if not self.closed:
            self.closed = True
            self._channel.close_reader()


class _FakeWriter:
    """`multiprocessing.connection.Connection` yazıcı ucunun bellek içi karşılığı."""

    def __init__(self, channel: _FakeChannel) -> None:
        self._channel = channel
        self.closed = False

    def send(self, item: Any) -> None:
        if self.closed:
            raise OSError("boru kapalı")
        self._channel.send(item)

    def close(self) -> None:
        if not self.closed:
            self.closed = True
            self._channel.close_writer()


def _make_pipe() -> tuple[_FakeReader, _FakeWriter]:
    channel = _FakeChannel()
    return _FakeReader(channel), _FakeWriter(channel)


@dataclass
class _FakeProcess:
    """`SpawnProcess` arayüzünü taklit eden denetlenebilir sahte alt süreç."""

    spec: ProxySpec
    child_events: _FakeWriter
    child_control: _FakeReader
    on_start: Callable[[_FakeProcess], None]
    clock: _FakeClock
    pid: int = 4242
    ignore_stop: bool = False
    ignore_terminate: bool = False
    stop_events: list[tuple[str, Any]] = field(default_factory=list)
    alive: bool = False
    exitcode: int | None = None
    terminated: bool = False
    killed: bool = False
    terminated_at: float | None = None
    killed_at: float | None = None
    control_messages: list[tuple[str, Any]] = field(default_factory=list)
    sentinel: object = field(default_factory=object)

    def start(self) -> None:
        self.alive = True
        self.child_control._channel.set_on_send(self._on_control)
        self.on_start(self)

    def is_alive(self) -> bool:
        return self.alive

    def emit(self, kind: str, data: Any = None) -> None:
        """Alt süreçten ana sürece olay yazar."""
        self.child_events.send((kind, data))

    def finish(self, code: int) -> None:
        """Alt süreci verilen çıkış koduyla sonlandırır ve boru uçlarını kapatır."""
        if not self.alive and self.exitcode is not None:
            return
        self.alive = False
        self.exitcode = code
        self.child_events.close()
        self.child_control.close()

    def terminate(self) -> None:
        self.terminated = True
        self.terminated_at = self.clock.monotonic()
        if not self.ignore_terminate:
            self.finish(-15)

    def kill(self) -> None:
        self.killed = True
        self.killed_at = self.clock.monotonic()
        self.finish(-9)

    def join(self, timeout: float | None = None) -> None:
        _ = timeout

    def _on_control(self, item: Any) -> None:
        self.control_messages.append(item)
        kind, _ = item
        if kind == "stop" and not self.ignore_stop:
            for event_kind, event_data in self.stop_events:
                self.emit(event_kind, event_data)
            self.finish(0)


class _FakeHTTPResponse:
    def __init__(self, payload: bytes) -> None:
        self._payload = payload

    def read(self, amt: int | None = None) -> bytes:
        return self._payload if amt is None else self._payload[:amt]


class _FakeHTTPConnection:
    """Sağlık denetimi için gerçek ağ açmayan sahte HTTP bağlantısı."""

    def __init__(
        self,
        host: str,
        port: int,
        timeout: float = 10.0,
        *,
        responder: Callable[[str, int, str, str], bytes],
    ) -> None:
        self._host = host
        self._port = port
        self._timeout = timeout
        self._responder = responder
        self._reply: bytes | None = None
        self.closed = False

    def request(self, method: str, url: str) -> None:
        self._reply = self._responder(self._host, self._port, method, url)

    def getresponse(self) -> _FakeHTTPResponse:
        assert self._reply is not None
        return _FakeHTTPResponse(self._reply)

    def close(self) -> None:
        self.closed = True


class _FakeSpawnContext:
    def __init__(
        self,
        behaviors: list[Callable[[_FakeProcess], None]],
        clock: _FakeClock,
        spawned: list[_FakeProcess],
    ) -> None:
        self._behaviors = behaviors
        self._clock = clock
        self._spawned = spawned

    def Pipe(self, *, duplex: bool = False) -> tuple[_FakeReader, _FakeWriter]:
        assert not duplex
        return _make_pipe()

    def Process(
        self,
        *,
        target: Callable[..., Any],
        args: tuple[Any, ...],
        name: str,
        daemon: bool,
    ) -> _FakeProcess:
        _ = (target, name, daemon)
        spec, parent_child_events, parent_child_control = args
        child_events = cast(_FakeWriter, parent_child_events)._channel.dup_writer()
        child_control = cast(_FakeReader, parent_child_control)._channel.dup_reader()
        index = len(self._spawned)
        behavior = self._behaviors[index] if index < len(self._behaviors) else self._behaviors[-1]
        proc = _FakeProcess(
            spec=spec,
            child_events=child_events,
            child_control=child_control,
            on_start=behavior,
            clock=self._clock,
            pid=5000 + index,
        )
        self._spawned.append(proc)
        return proc


class _ProxyHarness:
    """`ProxyManager` testleri için süreç, boru, port ve sağlık denetimi düzeneği."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
        self.tmp_path = tmp_path
        self.clock = _FakeClock()
        self.spawned: list[_FakeProcess] = []
        self.behaviors: list[Callable[[_FakeProcess], None]] = []
        self.busy_ports: set[int] = set()
        self.busy_udp_ports: set[int] = set()
        self.candidates: list[int] = [8080, 8081]
        self.health_responder: Callable[[str, int, str, str], bytes] | None = None
        self.health_calls: list[tuple[str, int, str, str]] = []

        monkeypatch.setattr(proxy_manager, "network_available", lambda: True)
        monkeypatch.setattr(proxy_manager, "port_is_free", lambda port: port not in self.busy_ports)
        monkeypatch.setattr(proxy_manager, "udp_port_is_free", lambda port: port not in self.busy_udp_ports)
        monkeypatch.setattr(proxy_manager, "candidate_ports", self._candidate_ports)
        monkeypatch.setattr(proxy_manager, "wait", self._wait)
        monkeypatch.setattr(proxy_manager, "time", _FakeTimeModule(self.clock))
        monkeypatch.setattr(proxy_manager, "multiprocessing", _FakeMpModule(self._get_context))
        monkeypatch.setattr(proxy_manager, "http", _FakeHttpModule(self._make_connection))

    def _candidate_ports(self, _first: int) -> Iterator[int]:
        return iter(self.candidates)

    def _wait(self, handles: list[Any], timeout: float | None = None) -> list[Any]:
        _ = handles
        if timeout is not None and timeout > 0:
            self.clock.advance(timeout)
        return []

    def _get_context(self, method: str) -> _FakeSpawnContext:
        assert method == "spawn"
        return _FakeSpawnContext(self.behaviors, self.clock, self.spawned)

    def _make_connection(self, host: str, port: int, timeout: float = 10.0) -> _FakeHTTPConnection:
        return _FakeHTTPConnection(host, port, timeout, responder=self._respond_health)

    def _respond_health(self, host: str, port: int, method: str, url: str) -> bytes:
        self.health_calls.append((host, port, method, url))
        if self.health_responder is not None:
            return self.health_responder(host, port, method, url)
        assert method == "GET"
        assert url == f"http://{HEALTH_HOST}/health"
        return self.spawned[-1].spec.health_token.encode("ascii")

    def manager(self, **kwargs: Any) -> ProxyManager:
        return ProxyManager(
            self.tmp_path / "network",
            ca_dir=self.tmp_path / "ca",
            **kwargs,
        )


class _FakeTimeModule:
    def __init__(self, clock: _FakeClock) -> None:
        self._clock = clock

    def monotonic(self) -> float:
        return self._clock.monotonic()

    def time(self) -> float:
        return time.time()


class _FakeMpModule:
    def __init__(self, getter: Callable[[str], _FakeSpawnContext]) -> None:
        self.get_context = getter


class _FakeHttpClientModule:
    def __init__(self, factory: Callable[[str, int, float], _FakeHTTPConnection]) -> None:
        self.HTTPConnection = factory
        self.HTTPException = http.client.HTTPException


class _FakeHttpModule:
    def __init__(self, factory: Callable[[str, int, float], _FakeHTTPConnection]) -> None:
        self.client = _FakeHttpClientModule(factory)


def _ready_behavior(
    *,
    ignore_stop: bool = False,
    ignore_terminate: bool = False,
    stop_events: list[tuple[str, Any]] | None = None,
) -> Callable[[_FakeProcess], None]:
    def run(proc: _FakeProcess) -> None:
        proc.ignore_stop = ignore_stop
        proc.ignore_terminate = ignore_terminate
        if stop_events is not None:
            proc.stop_events = list(stop_events)
        proc.emit("ready", proc.spec.port)

    return run


def _sample_flow(flow_id: str = "N000001") -> FlowSummary:
    return FlowSummary(
        flow_id=flow_id,
        ts_request=1.0,
        ts_response=1.25,
        scheme="http",
        host="api.example.test",
        port=80,
        method="GET",
        path="/notes",
        path_template="/notes",
        status=200,
    )


@pytest.fixture
def harness(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> _ProxyHarness:
    """Gerçek süreç ve soket açmadan `ProxyManager` test ortamı kurar."""
    return _ProxyHarness(monkeypatch, tmp_path)


# ---------------------------------------------------------------- ProxyManager yaşam döngüsü
def test_process_dies_before_ready_reports_exit_code_and_cleans_up(harness: _ProxyHarness) -> None:
    """Başlamadan ölen süreç çıkış koduyla bildirilir ve boş portta boşuna yeniden denenmez."""
    harness.behaviors = [lambda proc: proc.finish(42)]
    manager = harness.manager(port=8080)

    with pytest.raises(ProxyError) as exc_info:
        manager.start()

    message = str(exc_info.value)
    assert "kod 42" in message
    assert str(manager.log_path) in message
    assert len(harness.spawned) == 1
    assert not manager.alive
    assert manager.spec is None


def test_startup_failure_on_free_port_does_not_retry_other_ports(harness: _ProxyHarness) -> None:
    """Port boşken gelen başlatma hatasında öteki portları denemeden hata yükselir."""

    def fail_startup(proc: _FakeProcess) -> None:
        proc.emit("failed", "CA sertifikası okunamadı")

    harness.behaviors = [fail_startup]
    manager = harness.manager(port=8080)

    with pytest.raises(ProxyError, match="CA sertifikası okunamadı"):
        manager.start()

    assert len(harness.spawned) == 1
    assert harness.spawned[0].killed
    assert not manager.alive


def test_busy_port_retries_next_candidate_and_succeeds(harness: _ProxyHarness) -> None:
    """İlk aday port bağlanırken dolarsa sıradaki porta geçilir ve sağlık doğrulanır."""
    harness.candidates = [8080, 8081]
    harness.busy_ports = {8080}

    def busy_first(proc: _FakeProcess) -> None:
        proc.emit("failed", "address already in use")

    harness.behaviors = [busy_first, _ready_behavior()]
    ca_dir = harness.tmp_path / "ca"
    ca_dir.mkdir(parents=True, exist_ok=True)
    ca_file = ca_dir / CA_CERT_NAME
    ca_file.write_text("PEM", encoding="utf-8")

    manager = harness.manager(port=8080)
    spec = manager.start()

    assert spec.mode is NetworkMode.SYSTEM_PROXY
    assert spec.proxy_host == LOOPBACK
    assert spec.proxy_port == 8081
    assert spec.ca_cert_path == ca_file
    assert manager.alive
    assert [p.spec.port for p in harness.spawned] == [8080, 8081]


def test_all_candidate_ports_busy_raises_proxy_error(harness: _ProxyHarness) -> None:
    """Tüm aday portlar doluysa tüm denemeler temizlenir ve hata günlüğüyle bildirilir."""
    harness.candidates = [8080, 8081]
    harness.busy_ports = {8080, 8081}
    harness.behaviors = [
        lambda proc: proc.emit("failed", "8080 dolu"),
        lambda proc: proc.emit("failed", "8081 dolu"),
    ]
    manager = harness.manager(port=8080)

    with pytest.raises(ProxyError) as exc_info:
        manager.start()

    message = str(exc_info.value)
    assert "8081 dolu" in message
    assert str(manager.log_path) in message
    assert len(harness.spawned) == 2
    assert all(p.killed for p in harness.spawned)
    assert not manager.alive


def test_busy_wireguard_udp_port_fails_without_spawning(harness: _ProxyHarness) -> None:
    """WireGuard UDP portu doluysa alt süreç hiç başlatılmadan hata verilir."""
    harness.busy_udp_ports = {51820}
    harness.behaviors = [_ready_behavior()]
    manager = harness.manager(port=8080, wireguard_port=51820)

    with pytest.raises(ProxyError, match="UDP 51820"):
        manager.start()

    assert harness.spawned == []
    assert not manager.alive


def test_health_check_rejects_foreign_program_on_port(harness: _ProxyHarness) -> None:
    """Portta sağlık belirtecimiz yerine başka yanıt dönen program varsa süreç öldürülür."""
    harness.behaviors = [_ready_behavior()]
    harness.health_responder = lambda _h, _p, _m, _u: b"baska-program"
    manager = harness.manager(port=8080)

    with pytest.raises(ProxyError, match="başka bir program yanıt veriyor"):
        manager.start()

    assert harness.spawned[0].killed
    assert not manager.alive
    assert manager.spec is None


def test_health_check_connection_error_kills_proxy(harness: _ProxyHarness) -> None:
    """Sağlık isteği bağlantı hatası alırsa proxy süreci temizlenir ve hata yükselir."""

    def refuse(_h: str, _p: int, _m: str, _u: str) -> bytes:
        raise ConnectionRefusedError("bağlantı reddedildi")

    harness.behaviors = [_ready_behavior()]
    harness.health_responder = refuse
    manager = harness.manager(port=8080)

    with pytest.raises(ProxyError, match="sağlık isteğine yanıt vermedi"):
        manager.start()

    assert harness.spawned[0].killed
    assert not manager.alive


def test_startup_timeout_kills_hung_process(harness: _ProxyHarness) -> None:
    """Hazır bildirimini zaman aşımı içinde göndermeyen süreç öldürülür ve hata verilir."""
    harness.behaviors = [lambda _proc: None]
    manager = harness.manager(port=8080)

    with pytest.raises(ProxyError) as exc_info:
        manager.start()

    message = str(exc_info.value)
    assert f"{READY_TIMEOUT_S:.0f} sn içinde hazır olmadı" in message
    assert str(manager.log_path) in message
    assert len(harness.spawned) == 1
    assert harness.spawned[0].killed
    assert not manager.alive


def test_unresponsive_process_escalates_to_terminate(harness: _ProxyHarness) -> None:
    """Durdurma iletisine uymayan süreç süre dolunca terminate ile kapatılır."""
    harness.behaviors = [_ready_behavior(ignore_stop=True, ignore_terminate=False)]
    manager = harness.manager(port=8080)
    manager.start()
    started_stop = harness.clock.monotonic()

    outcome = manager.stop()

    proc = harness.spawned[0]
    assert outcome == "terminated"
    assert proc.terminated
    assert not proc.killed
    assert proc.terminated_at is not None
    assert proc.terminated_at - started_stop >= TERMINATE_AFTER_S
    assert not manager.alive
    assert manager.drain() == ([], [])


def test_stubborn_process_escalates_to_kill(harness: _ProxyHarness) -> None:
    """Hem stop iletisini hem terminate sinyalini yok sayan süreç kill ile sonlandırılır."""
    harness.behaviors = [_ready_behavior(ignore_stop=True, ignore_terminate=True)]
    manager = harness.manager(port=8080)
    manager.start()
    started_stop = harness.clock.monotonic()

    outcome = manager.stop()

    proc = harness.spawned[0]
    assert outcome == "killed"
    assert proc.terminated
    assert proc.killed
    assert proc.killed_at is not None
    assert proc.killed_at - started_stop >= KILL_AFTER_S
    assert not manager.alive
    assert manager.drain() == ([], [])


def test_double_stop_is_idempotent_and_keeps_buffered_events(harness: _ProxyHarness) -> None:
    """İki kez durdurma hata vermez ve henüz okunmamış son akışları korur."""
    flow = _sample_flow("N000007")
    notice = {"name": "tls_failed_server", "host": "api.example.test"}
    harness.behaviors = [
        _ready_behavior(stop_events=[("flow", (flow, [])), ("notice", notice)]),
    ]
    manager = harness.manager(port=8080)
    manager.start()

    first = manager.stop()
    second = manager.stop()
    flows, notices = manager.drain()

    assert first == "graceful"
    assert second == "already_dead"
    assert harness.spawned[0].control_messages == [("stop", None)]
    assert flows == [flow]
    assert notices == [notice]
    assert manager.drain() == ([], [])


def test_stop_before_start_returns_already_dead(harness: _ProxyHarness) -> None:
    """Hiç başlatılmamış yöneticide stop iki kez çağrılsa da already_dead döner."""
    manager = harness.manager(port=8080)

    assert manager.stop() == "already_dead"
    assert manager.stop() == "already_dead"


def test_unexpected_death_then_double_stop_reports_death_once(harness: _ProxyHarness) -> None:
    """Beklenmedik ölüm sonrası iki kez stop çağrılsa da proxy_died bir kez ve son akışla döner."""
    flow = _sample_flow("N000003")
    harness.behaviors = [_ready_behavior()]
    manager = harness.manager(port=8080)
    manager.start()

    proc = harness.spawned[0]
    proc.emit("flow", (flow, []))
    proc.emit("failed", "beklenmedik hata")
    proc.finish(137)

    assert manager.stop() == "already_dead"
    assert manager.stop() == "already_dead"

    flows, notices = manager.drain()
    assert flows == [flow]
    assert notices == [
        {"name": "proxy_error", "error": "beklenmedik hata"},
        {"name": "proxy_died", "exit_code": 137},
    ]
    assert manager.drain() == ([], [])


# ---------------------------------------------------------------- proxy_process alt süreç tarafı
def _make_spec(tmp_path: Path, **overrides: Any) -> ProxySpec:
    defaults: dict[str, Any] = {
        "host": LOOPBACK,
        "port": 8080,
        "confdir": tmp_path / "ca",
        "flows_path": tmp_path / "flows.jsonl",
        "log_path": tmp_path / "proxy.log",
        "epoch": 1700000000.0,
        "health_token": "gizli-saglik-belirteci",
    }
    defaults.update(overrides)
    return ProxySpec(**defaults)


def _run_proxy_main_safely(
    spec: ProxySpec,
    events_writer: _FakeWriter,
    control_reader: _FakeReader,
) -> None:
    """`proxy_main` çağrısı sonrası standart çıktı, log ve SIGINT durumunu geri yükler."""
    root = logging.getLogger()
    orig_stdout, orig_stderr = sys.stdout, sys.stderr
    orig_handlers = list(root.handlers)
    orig_level = root.level
    orig_sigint = signal.getsignal(signal.SIGINT)
    root.setLevel(logging.WARNING)
    try:
        proxy_main(spec, cast(Connection, events_writer), cast(Connection, control_reader))
    finally:
        sys.stdout, sys.stderr = orig_stdout, orig_stderr
        root.handlers[:] = orig_handlers
        root.setLevel(orig_level)
        signal.signal(signal.SIGINT, orig_sigint)


def test_proxy_main_sends_logged_errors_on_system_exit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """mitmproxy başlatma hatasıyla (SystemExit) çıkınca son hata satırları ana sürece gider."""
    spec = _make_spec(tmp_path)
    events_reader, events_writer = _make_pipe()
    control_reader, control_writer = _make_pipe()
    seen_sigint: list[Any] = []

    async def fake_serve(*_args: Any) -> None:
        seen_sigint.append(signal.getsignal(signal.SIGINT))
        logging.getLogger("mitmproxy").error("Address already in use: 8080")
        raise SystemExit(1)

    monkeypatch.setattr(proxy_process, "_serve", fake_serve)
    _run_proxy_main_safely(spec, events_writer, control_reader)
    events_writer.close()
    control_writer.close()

    assert seen_sigint == [signal.SIG_IGN]
    assert events_reader.recv(timeout=2.0) == ("failed", "Address already in use: 8080")
    assert "Address already in use: 8080" in spec.log_path.read_text(encoding="utf-8")


def test_proxy_main_sends_fallback_reason_on_silent_system_exit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Hata kaydı olmadan SystemExit olursa varsayılan başlatma hatası iletilir."""
    spec = _make_spec(tmp_path)
    events_reader, events_writer = _make_pipe()
    control_reader, control_writer = _make_pipe()

    async def fake_serve(*_args: Any) -> None:
        raise SystemExit(1)

    monkeypatch.setattr(proxy_process, "_serve", fake_serve)
    _run_proxy_main_safely(spec, events_writer, control_reader)
    events_writer.close()
    control_writer.close()

    assert events_reader.recv(timeout=2.0) == ("failed", "bilinmeyen başlatma hatası")


def test_proxy_main_redacts_secrets_in_exception_and_log(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Beklenmedik istisna ve uyarı günlüğü ana sürece ve diske maskelenerek yazılır."""
    secret = "CokGizliSifre99"
    bearer = "tok-gizli-123456"
    spec = _make_spec(
        tmp_path,
        secrets=(secret,),
        redaction_patterns=(r"(?i)bearer\s+(?P<secret>[a-z0-9._~+/=-]+)",),
    )
    events_reader, events_writer = _make_pipe()
    control_reader, control_writer = _make_pipe()

    async def fake_serve(*_args: Any) -> None:
        logging.getLogger("aegis.test").warning("Authorization: Bearer %s", bearer)
        raise RuntimeError(f"parola {secret} geçersiz")

    monkeypatch.setattr(proxy_process, "_serve", fake_serve)
    _run_proxy_main_safely(spec, events_writer, control_reader)
    events_writer.close()
    control_writer.close()

    kind, message = events_reader.recv(timeout=2.0)
    log_text = spec.log_path.read_text(encoding="utf-8")

    assert kind == "failed"
    assert message.startswith("RuntimeError: ")
    assert secret not in message
    assert redaction_token(secret) in message
    assert secret not in log_text
    assert bearer not in log_text
    assert redaction_token(secret) in log_text
    assert redaction_token(bearer) in log_text


class _FakeMode:
    def __init__(self, type_name: str) -> None:
        self.type_name = type_name


class _FakeServer:
    def __init__(self, type_name: str, port: int) -> None:
        self.mode = _FakeMode(type_name)
        self.listen_addrs = ((LOOPBACK, port),)


class _FakeProxyServerAddon:
    def __init__(self, servers: list[_FakeServer]) -> None:
        self.servers = servers


class _FakeAddonManager:
    def __init__(self, proxyserver: _FakeProxyServerAddon) -> None:
        self._proxyserver = proxyserver

    def get(self, name: str) -> _FakeProxyServerAddon:
        assert name == "proxyserver"
        return self._proxyserver


class _FakeEventLoop:
    def __init__(self) -> None:
        self.done: queue.SimpleQueue[str] = queue.SimpleQueue()

    def call_soon_threadsafe(self, fn: Callable[..., Any], *args: Any) -> None:
        fn(*args)
        self.done.put(getattr(fn, "__name__", "call"))


class _FakeMaster:
    def __init__(self, servers: list[_FakeServer]) -> None:
        self.addons = _FakeAddonManager(_FakeProxyServerAddon(servers))
        self.event_loop = _FakeEventLoop()
        self.shutdown_event = threading.Event()

    def shutdown(self) -> None:
        self.shutdown_event.set()


class _FakeChaosAddon:
    def __init__(self) -> None:
        self.active = False


def test_lifecycle_reports_regular_port_and_handles_control_commands() -> None:
    """`_Lifecycle` düzenli proxy portunu bildirir; watch, chaos ve stop komutlarını uygular."""
    events_reader, events_writer = _make_pipe()
    control_reader, control_writer = _make_pipe()
    outbox = proxy_process._Outbox(cast(Connection, events_writer))
    masker = FlowMasker()
    chaos = _FakeChaosAddon()
    master = _FakeMaster([_FakeServer("wireguard", 51820), _FakeServer("regular", 18080)])
    lifecycle = proxy_process._Lifecycle(
        master,
        masker,
        outbox,
        cast(Connection, control_reader),
        proxy_process._LastErrors(),
        chaos=chaos,
    )
    watched_secret = "IzlenenSir-77"
    try:
        lifecycle.running()
        assert events_reader.recv(timeout=2.0) == ("ready", 18080)

        control_writer.send(("watch", (watched_secret,)))
        master.event_loop.done.get(timeout=2.0)
        assert masker.redact(watched_secret) == redaction_token(watched_secret)

        control_writer.send(("chaos", True))
        master.event_loop.done.get(timeout=2.0)
        assert chaos.active

        control_writer.send(("chaos", False))
        master.event_loop.done.get(timeout=2.0)
        assert not chaos.active

        control_writer.send(("stop", None))
        assert master.shutdown_event.wait(timeout=2.0)
    finally:
        control_writer.close()
        outbox.close()


def test_lifecycle_shuts_down_when_parent_control_pipe_closes() -> None:
    """Ana süreç ölünce kapanan kontrol borusu sahipsiz proxy bırakmadan kapanışı tetikler."""
    events_reader, events_writer = _make_pipe()
    control_reader, control_writer = _make_pipe()
    outbox = proxy_process._Outbox(cast(Connection, events_writer))
    master = _FakeMaster([_FakeServer("regular", 18081)])
    lifecycle = proxy_process._Lifecycle(
        master,
        FlowMasker(),
        outbox,
        cast(Connection, control_reader),
        proxy_process._LastErrors(),
        chaos=None,
    )
    try:
        lifecycle.running()
        assert events_reader.recv(timeout=2.0) == ("ready", 18081)

        control_writer.send(("chaos", True))  # chaos kapalıyken yok sayılmalı
        control_writer.close()
        assert master.shutdown_event.wait(timeout=2.0)
    finally:
        outbox.close()


def test_lifecycle_suppresses_ready_when_startup_errors_recorded() -> None:
    """Başlatma sırasında hata kaydedildiyse hazır bildirimi gönderilmez."""
    events_reader, events_writer = _make_pipe()
    control_reader, control_writer = _make_pipe()
    outbox = proxy_process._Outbox(cast(Connection, events_writer))
    errors = proxy_process._LastErrors()
    record = logging.LogRecord("mitmproxy", logging.ERROR, "", 0, "CA hatası", (), None)
    errors.emit(record)
    master = _FakeMaster([_FakeServer("regular", 18082)])
    lifecycle = proxy_process._Lifecycle(
        master, FlowMasker(), outbox, cast(Connection, control_reader), errors
    )

    lifecycle.running()
    control_writer.close()
    outbox.close()

    assert not events_reader.poll(0)
    assert not master.shutdown_event.is_set()


def test_outbox_stops_cleanly_when_parent_pipe_is_closed() -> None:
    """Ana süreç borusu kapandıysa `_Outbox` hata fırlatmadan kapanır."""
    events_reader, events_writer = _make_pipe()
    outbox = proxy_process._Outbox(cast(Connection, events_writer))
    events_reader.close()

    outbox.send("notice", {"name": "gec"})
    outbox.close(timeout=2.0)

    assert not outbox._thread.is_alive()


def test_proxy_spec_hides_health_token_and_secrets_in_repr(tmp_path: Path) -> None:
    """`ProxySpec` metin gösteriminde sağlık belirteci ve sırlar görünmez."""
    spec = _make_spec(tmp_path, health_token="saglik-siri-99", secrets=("parola-12345",))
    rendered = repr(spec)

    assert "saglik-siri-99" not in rendered
    assert "parola-12345" not in rendered
