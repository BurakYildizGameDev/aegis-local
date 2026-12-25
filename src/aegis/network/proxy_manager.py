"""Proxy sürecinin yaşam döngüsü — TDD-1 §14.1, ADR 0007.

Ana süreçte mitmproxy import edilmez. `drain()` bloklamaz ve ana döngüden çağrılır (ADR 0004). Proxy süreci
ölürse koşu sürer: `proxy_died` bildirimi bir kez üretilir, o ana kadarki kayıtlar diskte kalır.
"""

from __future__ import annotations

import contextlib
import http.client
import importlib.util
import multiprocessing
import os
import secrets
import socket
import time
from collections.abc import Callable, Iterable, Iterator, Sequence
from multiprocessing.connection import Connection, wait
from multiprocessing.context import SpawnProcess
from pathlib import Path
from typing import Any, Literal

from aegis.core.config import OfflineMockConfig
from aegis.core.errors import ProxyError
from aegis.core.models import NetworkMode, NetworkSpec
from aegis.core.network import ChaosPin, FlowSummary, netloc
from aegis.network.chaos import ChaosRules
from aegis.network.outputs import write_network_outputs
from aegis.network.proxy_process import HEALTH_HOST, ProxySpec, proxy_main
from aegis.network.session_store import SessionStore

LOOPBACK = "127.0.0.1"
CA_CERT_NAME = "mitmproxy-ca-cert.pem"
REPORTED_ENDPOINTS = 50  # rapordaki tablo; tamamı endpoint_map.json'da
RAW_MAX_BYTES = 200 * 1024 * 1024
PORT_ATTEMPTS = 20
READY_TIMEOUT_S = 60.0  # soğuk diskte mitmproxy'nin ilk import'u uzun sürebilir
TERMINATE_AFTER_S = 5.0
KILL_AFTER_S = 10.0
INSTALL_HINT = "mitmproxy kurulu değil: `uv sync --extra network` (ya da `pip install aegis-local[network]`)"

StopOutcome = Literal["graceful", "terminated", "killed", "already_dead"]


def default_ca_dir() -> Path:
    """Aracın kendi CA'sı; kullanıcının `~/.mitmproxy` dizinine dokunulmaz."""
    return Path.home() / ".aegis" / "mitm-ca"


def network_available() -> bool:
    return all(importlib.util.find_spec(name) is not None for name in ("mitmproxy", "genson", "httpx"))


class ProxyManager:
    def __init__(
        self,
        network_dir: Path,
        *,
        port: int = 8080,
        ca_dir: Path | None = None,
        epoch: float | None = None,
        keep_raw: bool = True,
        raw_max_bytes: int = RAW_MAX_BYTES,
        upstream_insecure: bool = False,
        read_only: bool = False,
        emulator: bool = False,
        app_only: bool = False,
        wireguard_port: int | None = None,
        chaos_rules: ChaosRules | None = None,
        chaos_seed: int = 0,
        chaos_pin: ChaosPin | None = None,
        mock: OfflineMockConfig | None = None,
        redaction_patterns: Sequence[str] = (),
        secret_values: Iterable[str] = (),
        title: str = "AegisLocal ağ kaydı",
    ) -> None:
        self.network_dir = network_dir
        self.title = title
        self.ca_dir = ca_dir or default_ca_dir()
        self.sessions = SessionStore()
        self.spec: NetworkSpec | None = None
        self._port = port
        self._epoch = epoch
        self._keep_raw = keep_raw
        self._raw_max_bytes = raw_max_bytes
        self._upstream_insecure = upstream_insecure
        self._read_only = read_only
        self._emulator = emulator
        self._app_only = app_only
        self._wireguard_port = wireguard_port
        self._chaos_rules = chaos_rules
        self._chaos_seed = chaos_seed
        self._chaos_pin = chaos_pin
        self._mock = mock or OfflineMockConfig()
        self._chaos_active = False
        self._patterns = tuple(redaction_patterns)
        self._secrets = tuple(secret_values)
        self._health_token = secrets.token_hex(16)
        self._process: SpawnProcess | None = None
        self._events: Connection | None = None
        self._control: Connection | None = None
        self._watched: tuple[str, ...] = ()
        self._flows: list[FlowSummary] = []
        self._notices: list[dict[str, Any]] = []
        self._stopping = False
        self._death_reported = False

    @property
    def flows_path(self) -> Path:
        return self.network_dir / "flows.jsonl"

    @property
    def raw_flows_path(self) -> Path:
        return self.network_dir / "flows.mitm"

    @property
    def log_path(self) -> Path:
        return self.network_dir / "proxy.log"

    @property
    def pid(self) -> int | None:
        return self._process.pid if self._process else None

    @property
    def alive(self) -> bool:
        return self._process is not None and self._process.is_alive()

    # ---- başlatma
    def start(self) -> NetworkSpec:
        """Proxy'yi başlatır ve portta yanıt verenin gerçekten bizim proxy'miz olduğunu doğrular."""
        if self._process is not None:
            raise ProxyError("proxy zaten başlatıldı")
        if not network_available():
            raise ProxyError(INSTALL_HINT)
        self.network_dir.mkdir(parents=True, exist_ok=True)
        self.ca_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        if self._wireguard_port is not None and not udp_port_is_free(self._wireguard_port):
            raise ProxyError(
                f"WireGuard portu dolu (UDP {self._wireguard_port}); portu kullanan programı kapatın ya da "
                "`network.wireguard_port` değerini değiştirip tüneli cihaza yeniden ekleyin"
            )
        epoch = self._epoch if self._epoch is not None else time.time()
        error = ""
        for port in candidate_ports(self._port):
            listening, error = self._spawn(port, epoch)
            if listening is not None:
                self._check_health(listening)
                ca = self.ca_dir / CA_CERT_NAME
                self.spec = NetworkSpec(
                    mode=NetworkMode.SYSTEM_PROXY if self._wireguard_port is None else NetworkMode.WIREGUARD,
                    proxy_host=LOOPBACK,
                    proxy_port=listening,
                    ca_cert_path=ca if ca.is_file() else None,
                    app_only=self._app_only,
                )
                return self.spec
            if port_is_free(port):  # sorun port değil; başka port denemek sonucu değiştirmez
                break
        raise ProxyError(f"proxy başlatılamadı: {error} (günlük: {self.log_path})")

    def _spawn(self, port: int, epoch: float) -> tuple[int | None, str]:
        """(dinlenen port, "") ya da (None, hata)."""
        context = multiprocessing.get_context("spawn")  # her platformda aynı: fork asyncio ile güvenli değil
        # Uçların sınıfı platforma göre değişir (Windows: PipeConnection).
        event_pipe: Any = context.Pipe(duplex=False)
        control_pipe: Any = context.Pipe(duplex=False)
        events, child_events = event_pipe
        child_control, control = control_pipe
        spec = ProxySpec(
            host=LOOPBACK,
            port=port,
            confdir=self.ca_dir.resolve(),
            flows_path=self.flows_path.resolve(),
            log_path=self.log_path.resolve(),
            epoch=epoch,
            health_token=self._health_token,
            raw_flows_path=self.raw_flows_path.resolve() if self._keep_raw else None,
            raw_max_bytes=self._raw_max_bytes,
            upstream_insecure=self._upstream_insecure,
            read_only=self._read_only,
            emulator=self._emulator,
            wireguard_port=self._wireguard_port,
            chaos_rules=self._chaos_rules,
            chaos_seed=self._chaos_seed,
            chaos_pin=self._chaos_pin,
            mock=self._mock,
            redaction_patterns=self._patterns,
            secrets=self._secrets,
        )
        process = context.Process(
            target=proxy_main, args=(spec, child_events, child_control), name="aegis-proxy", daemon=True
        )
        process.start()
        # Uçların ana süreçteki kopyası açık kalırsa karşı tarafın ölümü EOF olarak görülmez.
        child_events.close()
        child_control.close()
        self._process, self._events, self._control = process, events, control
        error = f"{READY_TIMEOUT_S:.0f} sn içinde hazır olmadı"
        if events.poll(READY_TIMEOUT_S):  # süreç ölürse boru kapanır ve poll hemen döner
            try:
                kind, data = events.recv()
            except (EOFError, OSError):
                process.join(2)
                kind, data = "failed", f"süreç başlarken çıktı (kod {process.exitcode})"
            if kind == "ready":
                return int(data), ""
            error = str(data)
        self._kill()
        return None, error

    def _check_health(self, port: int) -> None:
        connection = http.client.HTTPConnection(LOOPBACK, port, timeout=10)
        try:
            connection.request("GET", f"http://{HEALTH_HOST}/health")
            answer = connection.getresponse().read(200).decode("ascii", errors="replace")
        except (OSError, http.client.HTTPException) as exc:
            self._kill()
            raise ProxyError(f"proxy sağlık isteğine yanıt vermedi: {exc}") from exc
        finally:
            connection.close()
        if answer != self._health_token:
            self._kill()
            raise ProxyError(f"{LOOPBACK}:{port} adresinde başka bir program yanıt veriyor")

    # ---- koşu sırasında
    def watch_strings(self, values: tuple[str, ...]) -> None:
        """Aranan ve maskelenen değerler (ADR 0017 ile aynı sözleşme). Canary'ler biçimlerinden tanınır."""
        if values == self._watched or self._control is None:
            return
        self._watched = values
        with contextlib.suppress(OSError, ValueError):  # süreç öldüyse drain() bildirir
            self._control.send(("watch", values))

    def set_chaos(self, active: bool) -> None:
        if active == self._chaos_active or self._control is None or self._chaos_rules is None:
            return
        self._chaos_active = active
        with contextlib.suppress(OSError, ValueError):  # süreç öldüyse drain() bildirir
            self._control.send(("chaos", active))

    def drain(self) -> tuple[list[FlowSummary], list[dict[str, Any]]]:
        """Son çağrıdan beri tamamlanan akışlar ve teknik bildirimler. BLOKLAMAZ."""
        process = self._process
        died = (
            process is not None and not self._stopping and not self._death_reported and not process.is_alive()
        )
        self._pump()  # ölüm denetiminden SONRA: süreç ölmeden yazdıkları da okunur
        if died and process is not None:
            self._death_reported = True
            self._notices.append({"name": "proxy_died", "exit_code": process.exitcode})
        flows, notices = self._flows, self._notices
        self._flows, self._notices = [], []
        return flows, notices

    def _pump(self) -> None:
        while self._events is not None:
            try:
                if not self._events.poll(0):
                    return
                kind, data = self._events.recv()
            except (EOFError, OSError):
                self._events.close()
                self._events = None
                return
            if kind == "flow":
                summary, credentials = data
                self._flows.append(summary)
                for credential in credentials:
                    self.sessions.add(credential)
            elif kind == "notice":
                self._notices.append(data)
            elif kind == "failed":
                self._notices.append({"name": "proxy_error", "error": data})

    # ---- kapanış
    def stop(
        self, terminate_after_s: float = TERMINATE_AFTER_S, kill_after_s: float = KILL_AFTER_S
    ) -> StopOutcome:
        """Kapanış merdiveni: düzgün kapatma → terminate → kill. Yinelenebilir. Son akışlar ve bildirimler
        sonraki `drain()` çağrısıyla alınır."""
        process = self._process
        if process is None or not process.is_alive():
            self._flows, self._notices = self.drain()
            self._stopping = True
            self._close()
            return "already_dead"
        self._stopping = True
        outcome: StopOutcome = "graceful"
        started = time.monotonic()
        if self._control is not None:
            with contextlib.suppress(OSError, ValueError):
                self._control.send(("stop", None))
        if not self._wait_exit(process, started + terminate_after_s):
            outcome = "terminated"
            process.terminate()
            if not self._wait_exit(process, started + kill_after_s):
                outcome = "killed"
                process.kill()
                process.join(5)
        self._pump()
        self._close()
        return outcome

    def summarize(self, skip_host: Callable[[str], bool] = lambda host: False) -> dict[str, Any]:
        """Diskteki kayıttan `endpoint_map.json`, `openapi.json` ve `sessions.json` üretir."""
        found = write_network_outputs(self.network_dir, self.title, self.sessions, skip_host)
        table = [
            {
                "endpoint": f"{e.method} {e.scheme}://{netloc(e.host, e.port)}{e.path_template}",
                "calls": e.calls,
                "statuses": e.statuses,
                "mean_ms": e.mean_ms,
            }
            for e in sorted(found.endpoints, key=lambda e: -e.calls)[:REPORTED_ENDPOINTS]
        ]
        return {
            "flows": found.flows,
            "endpoints": len(found.endpoints),
            "hosts": found.hosts,
            "endpoint_table": table,
        }

    def _wait_exit(self, process: SpawnProcess, deadline: float) -> bool:
        """Beklerken boruyu boşaltır: dolu boru alt sürecin son kayıtları yazıp çıkmasını engellerdi."""
        while process.is_alive():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            handles: list[Any] = [process.sentinel]
            if self._events is not None:
                handles.append(self._events)
            wait(handles, min(remaining, 0.5))
            self._pump()
        return True

    def _kill(self) -> None:
        if self._process is not None:
            if self._process.is_alive():
                self._process.kill()
            self._process.join(5)
        self._close()
        self._process = None

    def _close(self) -> None:
        for conn in (self._events, self._control):
            if conn is not None:
                conn.close()
        self._events = self._control = None


# ---------------------------------------------------------------- port seçimi
def port_is_free(port: int) -> bool:
    """Hem dinleyerek hem bağlanarak bakılır: Windows, 0.0.0.0'da dinlenen bir portu 127.0.0.1'de yeniden
    açmaya izin verir ve o programın trafiği sessizce bize gelirdi."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        if os.name == "posix":  # kapanmış bağlantılar (TIME_WAIT) portu dolu göstermesin
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind((LOOPBACK, port))
        except OSError:
            return False
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(0.3)
        return probe.connect_ex((LOOPBACK, port)) != 0


def udp_port_is_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        try:
            probe.bind((LOOPBACK, port))
        except OSError:
            return False
    return True


def candidate_ports(first: int) -> Iterator[int]:
    """`first` doluysa sıradaki portlar; hiçbiri olmazsa işletim sisteminin verdiği boş port."""
    for port in range(first, min(first + PORT_ATTEMPTS, 65536)):
        if port_is_free(port):
            yield port
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind((LOOPBACK, 0))
        fallback = int(probe.getsockname()[1])
    yield fallback
