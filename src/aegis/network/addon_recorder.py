"""mitmproxy eklentisi: akışları kaydeder — TDD-1 §14.1–14.2, ADR 0007.

Proxy sürecinde çalışır. Her tamamlanan akış için `network/flows.jsonl`'a bir satır yazar, ham akışı
`network/flows.mitm`'e ekler (boyut sınırında döndürülür) ve özeti ana sürece gönderir. İstek ve
yanıtı DEĞİŞTİRMEZ; tek istisna ana sürecin sağlık isteğidir (`HEALTH_HOST`), o da kaydedilmez.
Emülatörün `10.0.2.2` adresi bağlanırken bu bilgisayara çevrilir, kayıtta olduğu gibi kalır.

Proxy CA'sını reddeden bir adresin sonraki bağlantıları çözülmeden geçirilir: içerik zaten görülemiyor,
uygulamanın (ve sistem servislerinin) ağı ise çalışmaya devam eder (ADR 0029).
"""

from __future__ import annotations

import io
import logging
import os
import time
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from typing import IO, Any, BinaryIO

from mitmproxy import connection, http, tls
from mitmproxy.io import FlowWriter
from mitmproxy.proxy import server_hooks

from aegis.network.addon_readonly import is_outside
from aegis.network.addon_replay import MOCK_KEY
from aegis.network.chaos import CHAOS_KEY
from aegis.network.flow_model import FlowRecord, RawChaos, RawFlow, RawMessage, build_record
from aegis.network.masking import FlowMasker
from aegis.network.proxy_process import HEALTH_HOST
from aegis.network.session_store import Credential, extract_credentials

log = logging.getLogger(__name__)

_FLOW_ID = "aegis_flow_id"
# Boyutu baştan bilinmeyen sürekli yanıtlar tamponlanırsa istemci hiç veri alamaz.
_STREAMED_TYPES = ("text/event-stream", "video/", "audio/", "multipart/x-mixed-replace")

Send = Callable[[str, Any], None]
EMULATOR_HOST = "10.0.2.2"  # Android emülatöründe geliştirme bilgisayarının adresi
TlsKey = tuple[str, int]  # (SNI ya da adres, port)


class RawLog:
    """`flows.mitm`: sınırı aşacakken `flows.1.mitm`, `flows.2.mitm`... (1 = en yeni eski parça).

    Bir parça sınırı yalnızca tek bir akış sınırdan büyükse aşar; akışlar bölünmez."""

    def __init__(self, path: Path, max_bytes: int, keep: int) -> None:
        self.path = path
        self.max_bytes = max_bytes
        self.keep = keep
        self.rotations = 0
        self._fh: BinaryIO = self._open()

    def _open(self) -> BinaryIO:
        # Ham kayıt gerçek parola ve token içerir: yalnızca kullanıcı okuyabilir (POSIX).
        fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_BINARY", 0), 0o600)
        return os.fdopen(fd, "wb")

    def part(self, number: int) -> Path:
        return self.path.with_name(f"{self.path.stem}.{number}{self.path.suffix}") if number else self.path

    def add(self, flow: http.HTTPFlow) -> bool:
        """Akışı yazar; döndürme olduysa True."""
        buffer = io.BytesIO()
        FlowWriter(buffer).add(flow)
        size = self._fh.tell()
        rotated = size > 0 and size + buffer.tell() > self.max_bytes
        if rotated:
            self._rotate()
        self._fh.write(buffer.getbuffer())
        self._fh.flush()
        return rotated

    def _rotate(self) -> None:
        self._fh.close()
        for number in range(self.keep, 0, -1):
            if self.part(number - 1).is_file():
                os.replace(self.part(number - 1), self.part(number))
        self.rotations += 1
        self._fh = self._open()

    def close(self) -> None:
        self._fh.close()


class RecorderAddon:
    def __init__(
        self,
        flows_path: Path,
        masker: FlowMasker,
        send: Send,
        *,
        epoch: float,
        health_token: str,
        raw_log: RawLog | None = None,
        emulator: bool = False,
        read_only: bool = False,
    ) -> None:
        self.emulator = emulator
        self.read_only = read_only
        self.masker = masker
        self.send = send
        self.epoch = epoch
        self.health_token = health_token
        self.raw_log = raw_log
        self.count = 0
        self._active: dict[str, http.HTTPFlow] = {}
        self._aliased: set[str] = set()  # adresi bilgisayara çevrilen sunucu bağlantıları
        self._tls_errors: dict[str, str] = {}  # sunucu bağlantısı → TLS hatası
        self._trusted: set[TlsKey] = set()  # en az bir istemcinin CA'yı kabul ettiği adresler
        self._rejections: Counter[TlsKey] = Counter()
        self._passthrough: set[TlsKey] = set()
        self._fh: IO[str] = flows_path.open("a", encoding="utf-8", newline="\n")

    # ---- bağlantı
    def server_connect(self, data: server_hooks.ServerConnectionHookData) -> None:
        """Emülatörde `10.0.2.2` bilgisayarın kendisidir; bağlantıyı kuran proxy ise zaten bilgisayardadır."""
        address = data.server.address
        if self.emulator and address and address[0] == EMULATOR_HOST:
            data.server.address = ("127.0.0.1", address[1])
            self._aliased.add(data.server.id)

    def _tls_key(self, sni: str | None, server: connection.Server) -> TlsKey:
        """Uygulamanın kullandığı adres (çevrilmiş olan değil)."""
        host, port = (str(server.address[0]), int(server.address[1])) if server.address else ("", 0)
        return (sni or (EMULATOR_HOST if server.id in self._aliased else host), port)

    # ---- HTTP
    def requestheaders(self, flow: http.HTTPFlow) -> None:
        if flow.request.host == HEALTH_HOST:
            return
        self.count += 1
        flow.metadata[_FLOW_ID] = f"N{self.count:06d}"
        self._active[flow.id] = flow

    def request(self, flow: http.HTTPFlow) -> None:
        if flow.request.host == HEALTH_HOST:
            flow.response = http.Response.make(200, self.health_token, {"content-type": "text/plain"})

    def responseheaders(self, flow: http.HTTPFlow) -> None:
        if flow.response is None:
            return
        if flow.response.headers.get("content-type", "").lower().startswith(_STREAMED_TYPES):
            flow.response.stream = True

    def response(self, flow: http.HTTPFlow) -> None:
        if flow.websocket is None:
            self._finish(flow)

    def websocket_end(self, flow: http.HTTPFlow) -> None:
        self._finish(flow)

    def error(self, flow: http.HTTPFlow) -> None:
        self._finish(flow)

    def _finish(self, flow: http.HTTPFlow, error: str | None = None) -> None:
        if self._active.pop(flow.id, None) is None:
            return
        try:
            record, credentials = self._record(flow, error)
        except Exception as exc:
            # Tek bir beklenmedik gövde yakalamayı durdurmamalı; kayıp akış sessiz de kalmamalı.
            log.exception("akış kaydedilemedi")
            self.notice("flow_record_failed", flow_id=flow.metadata[_FLOW_ID], error=type(exc).__name__)
            return
        self._fh.write(record.model_dump_json(exclude_defaults=True) + "\n")
        self._fh.flush()
        self.send("flow", (record.summary(), credentials))
        if self.raw_log is not None and self.raw_log.add(flow):
            self.notice("flow_log_rotated", rotations=self.raw_log.rotations, keep=self.raw_log.keep)

    def _record(self, flow: http.HTTPFlow, error: str | None) -> tuple[FlowRecord, list[Credential]]:
        raw = self._raw(flow, error)
        credentials = extract_credentials(raw.served)
        self.masker.learn(c.secret for c in credentials if c.worth_learning)
        return build_record(raw, self.masker), credentials

    def _raw(self, flow: http.HTTPFlow, error: str | None) -> RawFlow:
        request, response = flow.request, flow.response
        ended = (response.timestamp_end or response.timestamp_start) if response else None
        chaos = _chaos(flow)
        if chaos is not None:
            ended = time.time()  # yanıtın uygulamaya gittiği an: gecikme dahil
            if chaos.effect == "kill_connection":
                response, ended = None, None
        return RawFlow(
            flow_id=flow.metadata[_FLOW_ID],
            raw_id=flow.id,
            ts_request=request.timestamp_start - self.epoch,
            scheme=request.scheme,
            host=request.pretty_host,
            port=request.port,
            method=request.method,
            target=request.path,
            request=_message(request),
            ts_response=ended - self.epoch if ended is not None else None,
            status=response.status_code if response else None,
            response=_message(response) if response else RawMessage(),
            error=error or (flow.error.msg if flow.error else None),
            tls_error=self._tls_errors.get(flow.server_conn.id),
            chaos=chaos,
            mocked=flow.metadata.get(MOCK_KEY),
        )

    # ---- TLS
    def tls_clienthello(self, data: tls.ClientHelloData) -> None:
        if self._tls_key(data.client_hello.sni, data.context.server) in self._passthrough:
            data.ignore_connection = True

    def tls_established_client(self, data: tls.TlsData) -> None:
        self._trusted.add(self._tls_key(data.conn.sni, data.context.server))

    def tls_failed_client(self, data: tls.TlsData) -> None:
        """İstemci proxy sertifikasını reddetti (CA'ya güvenmiyor ya da sertifika sabitleme).

        Sertifika uyarısı kesin kanıttır. El sıkışırken kopan bağlantı (ör. o anda durdurulan uygulama) ise
        ancak yinelenirse ve adres hiç kabul edilmediyse ret sayılır (`confirmed`)."""
        key = self._tls_key(data.conn.sni, data.context.server)
        self._rejections[key] += 1
        trusted = key in self._trusted
        # Kopan bağlantının iletisi de "may indicate that the client does not trust …" diye biter.
        certain = (data.conn.error or "").startswith("The client does not trust")
        confirmed = certain or (self._rejections[key] >= 2 and not trusted)
        # Yalnız okuma kipinde içi görülemeyen bağlantı geçirilmez: yazma isteği taşıyabilir.
        if confirmed and not trusted and not (self.read_only and is_outside(key[0])):
            self._passthrough.add(key)
        self._tls_notice("tls_failed_client", data, confirmed=confirmed, passthrough=key in self._passthrough)

    def tls_failed_server(self, data: tls.TlsData) -> None:
        """Gerçek sunucunun sertifikası doğrulanamadı (ör. geliştirme sunucusunun kendi imzası)."""
        self._tls_errors[data.conn.id] = data.conn.error or "TLS kurulamadı"
        self._tls_notice("tls_failed_server", data)

    def _tls_notice(self, name: str, data: tls.TlsData, **extra: Any) -> None:
        host, port = self._tls_key(data.conn.sni, data.context.server)
        self.notice(name, host=host, port=port, error=data.conn.error or "", **extra)

    def notice(self, name: str, **data: Any) -> None:
        self.send("notice", {"name": name, **data})

    def done(self) -> None:
        """Kapanış: yanıtı gelmemiş istekler de kayda geçer."""
        for flow in list(self._active.values()):
            self._finish(flow, "yakalama bittiğinde yanıt tamamlanmamıştı")
        self._fh.close()
        if self.raw_log is not None:
            self.raw_log.close()


def _chaos(flow: http.HTTPFlow) -> RawChaos | None:
    note = flow.metadata.get(CHAOS_KEY)
    if note is None:
        return None
    return RawChaos(
        rule_id=note["rule_id"],
        effect=note["effect"],
        detail=note["detail"],
        status=note["status"],
        field=note["field"],
        response=RawMessage(tuple((name, value) for name, value in note["headers"]), note["body"]),
    )


def _message(message: http.Request | http.Response) -> RawMessage:
    headers = tuple(message.headers.items(multi=True))
    if message.raw_content is None:  # akıtıldı (stream_large_bodies)
        length = message.headers.get("content-length", "")
        return RawMessage(headers, None, int(length) if length.isdigit() else None)
    return RawMessage(headers, message.get_content(strict=False) or b"")
