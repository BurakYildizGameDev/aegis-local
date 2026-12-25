"""Proxy alt sürecinin giriş noktası — TDD-1 §14.1, ADR 0007.

`spawn` ile başlatılır: `ProxySpec` ve iki boru ucu dışında ana süreçten hiçbir şey devralmaz. mitmproxy
yalnızca bu süreçte import edilir.

Kontrol borusunun kapanması ana sürecin öldüğü anlamına gelir: proxy kendini kapatır, portu tutan sahipsiz
bir süreç kalmaz.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import queue
import signal
import sys
import threading
import traceback
from dataclasses import dataclass, field
from multiprocessing.connection import Connection
from pathlib import Path
from typing import IO, Any

from aegis.core.config import OfflineMockConfig
from aegis.core.network import ChaosPin
from aegis.network.chaos import ChaosEngine, ChaosRules
from aegis.network.masking import FlowMasker

HEALTH_HOST = "aegis-proxy.invalid"  # RFC 2606: gerçek bir host olamaz
STREAM_LARGE_BODIES = "5m"  # daha büyük gövde istemciye akıtılır, saklanmaz


@dataclass(frozen=True)
class ProxySpec:
    """Alt sürece aktarılan her şey; picklable olmalı. Sırlar komut satırında görünmez (boruyla gider)."""

    host: str
    port: int
    confdir: Path
    flows_path: Path
    log_path: Path
    epoch: float  # koşu saatinin sıfırına denk gelen duvar saati (time.time())
    health_token: str = field(repr=False)
    raw_flows_path: Path | None = None
    raw_max_bytes: int = 200 * 1024 * 1024
    raw_keep: int = 2
    upstream_insecure: bool = False
    read_only: bool = False
    wireguard_port: int | None = None  # doluysa WireGuard sunucusu da açılır (ADR 0032)
    chaos_rules: ChaosRules | None = None
    chaos_seed: int = 0
    chaos_pin: ChaosPin | None = None
    mock: OfflineMockConfig = field(default_factory=OfflineMockConfig)
    emulator: bool = False  # 10.0.2.2 → bu bilgisayar
    redaction_patterns: tuple[str, ...] = ()
    secrets: tuple[str, ...] = field(default=(), repr=False)


class _Outbox:
    """Ana sürece giden iletiler ayrı thread'den yazılır: ana süreç uzun bir adımdayken boru dolarsa
    proxy'nin olay döngüsü (ve uygulamanın trafiği) beklemez."""

    def __init__(self, conn: Connection) -> None:
        self._conn = conn
        self._queue: queue.SimpleQueue[tuple[str, Any] | None] = queue.SimpleQueue()
        self._thread = threading.Thread(target=self._run, name="aegis-outbox", daemon=True)
        self._thread.start()

    def send(self, kind: str, data: Any = None) -> None:
        self._queue.put((kind, data))

    def close(self, timeout: float = 3.0) -> None:
        self._queue.put(None)
        self._thread.join(timeout)

    def _run(self) -> None:
        while (item := self._queue.get()) is not None:
            try:
                self._conn.send(item)
            except (OSError, ValueError):  # ana süreç gitti
                return


class _RedactingFormatter(logging.Formatter):
    def __init__(self, masker: FlowMasker) -> None:
        super().__init__("%(asctime)s %(levelname)s %(name)s: %(message)s")
        self._masker = masker

    def format(self, record: logging.LogRecord) -> str:
        return self._masker.redact(super().format(record))


class _LastErrors(logging.Handler):
    """Başlatma hatasının metni (ör. port dolu) ana sürece iletilebilsin diye."""

    def __init__(self) -> None:
        super().__init__(logging.ERROR)
        self.messages: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.messages = [*self.messages[-4:], record.getMessage()]


def proxy_main(spec: ProxySpec, events: Connection, control: Connection) -> None:
    # Ctrl+C konsoldaki tüm süreçlere gider; kapanışı ana süreç yönetir.
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    outbox = _Outbox(events)
    masker = FlowMasker(spec.redaction_patterns, spec.secrets)
    errors = _LastErrors()
    with spec.log_path.open("a", encoding="utf-8", buffering=1) as log_file:
        sys.stdout = sys.stderr = log_file
        _configure_logging(log_file, masker, errors)
        try:
            asyncio.run(_serve(spec, masker, outbox, control, errors))
        except SystemExit:  # mitmproxy'nin ErrorCheck eklentisi: başlatma hatası
            outbox.send("failed", "; ".join(errors.messages) or "bilinmeyen başlatma hatası")
        except Exception as exc:
            log_file.write(masker.redact(traceback.format_exc()))
            outbox.send("failed", f"{type(exc).__name__}: {masker.redact(str(exc))}")
        finally:
            outbox.close()
            logging.getLogger().handlers.clear()
            sys.stdout, sys.stderr = sys.__stdout__, sys.__stderr__


def _configure_logging(stream: IO[str], masker: FlowMasker, errors: _LastErrors) -> None:
    handler = logging.StreamHandler(stream)
    handler.setLevel(logging.WARNING)
    handler.setFormatter(_RedactingFormatter(masker))
    logging.getLogger().handlers[:] = [handler, errors]


async def _serve(
    spec: ProxySpec, masker: FlowMasker, outbox: _Outbox, control: Connection, errors: _LastErrors
) -> None:
    from mitmproxy import options
    from mitmproxy.tools.dump import DumpMaster

    from aegis.network.addon_chaos import ChaosAddon
    from aegis.network.addon_readonly import ReadOnlyAddon
    from aegis.network.addon_recorder import RawLog, RecorderAddon
    from aegis.network.addon_replay import ReplayAddon, load_recording

    master = DumpMaster(
        options.Options(listen_host=spec.host, listen_port=spec.port, confdir=str(spec.confdir)),
        with_termlog=False,
        with_dumper=False,
    )
    modes = [f"regular@{spec.host}:{spec.port}"]
    if spec.wireguard_port is not None:
        modes.append(f"wireguard@{spec.host}:{spec.wireguard_port}")
    master.options.update(
        mode=modes,
        onboarding=False,
        ssl_insecure=spec.upstream_insecure,
        stream_large_bodies=STREAM_LARGE_BODIES,
    )
    if spec.mock.file is not None:
        # Sunucu kapalı olabilir: ona ancak kayıtta olmayan bir istek geçirilirse bağlanılır.
        master.options.update(connection_strategy="lazy")
    raw_log = RawLog(spec.raw_flows_path, spec.raw_max_bytes, spec.raw_keep) if spec.raw_flows_path else None
    recorder = RecorderAddon(
        spec.flows_path,
        masker,
        outbox.send,
        epoch=spec.epoch,
        health_token=spec.health_token,
        raw_log=raw_log,
        emulator=spec.emulator,
        read_only=spec.read_only,
    )
    chaos = (
        ChaosAddon(ChaosEngine(spec.chaos_rules, spec.chaos_seed, spec.chaos_pin))
        if spec.chaos_rules
        else None
    )
    if chaos is not None:
        master.addons.add(chaos)  # kayıttan önce: kayda uygulamanın gördüğü yanıt girer
    if spec.mock.file is not None:
        recording = load_recording(Path(spec.mock.file), spec.mock.match)
        master.addons.add(ReplayAddon(recording, spec.mock.on_missing))
    if spec.read_only:
        master.addons.add(ReadOnlyAddon(outbox.send))
    master.addons.add(recorder, _Lifecycle(master, masker, outbox, control, errors, chaos))
    await master.run()


class _Lifecycle:
    """Sunucular dinlemeye geçince gerçek portu bildirir ve kontrol borusunu okumaya başlar. Daha erken
    okunsaydı `Master.run()` başlarken kapatma isteğini silerdi."""

    def __init__(
        self,
        master: Any,
        masker: FlowMasker,
        outbox: _Outbox,
        control: Connection,
        errors: _LastErrors,
        chaos: Any = None,
    ) -> None:
        self._chaos = chaos
        self._master = master
        self._masker = masker
        self._outbox = outbox
        self._control = control
        self._errors = errors

    def running(self) -> None:
        if self._errors.messages:
            # Port açıldı ama başka bir eklenti (ör. okunamayan CA dosyası) hata verdi: mitmproxy birazdan
            # çıkacak. "Hazır" denmez, neden `failed` iletisiyle gider.
            return
        threading.Thread(target=self._control_loop, name="aegis-control", daemon=True).start()
        servers = self._master.addons.get("proxyserver").servers
        addresses = [server.listen_addrs for server in servers if server.mode.type_name == "regular"]
        if addresses and addresses[0]:
            self._outbox.send("ready", addresses[0][0][1])

    def _control_loop(self) -> None:
        with contextlib.suppress(EOFError, OSError, RuntimeError):  # RuntimeError: olay döngüsü kapandı
            while True:
                kind, data = self._control.recv()
                if kind == "stop":
                    break
                if kind == "watch":
                    # Maskeleyici olay döngüsünde kullanılıyor: değişiklik de orada yapılır.
                    self._master.event_loop.call_soon_threadsafe(self._masker.watch, data)
                if kind == "chaos" and self._chaos is not None:
                    self._master.event_loop.call_soon_threadsafe(setattr, self._chaos, "active", data)
        with contextlib.suppress(RuntimeError):
            self._master.shutdown()
