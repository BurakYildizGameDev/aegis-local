"""mitmproxy eklentisi: istekleri önceki bir koşunun `flows.mitm` kaydından yanıtlar — TDD-1 §14.4, ADR 0033.

Kayıtta olmayan isteğe `on_missing`'e göre 404/502 döner ya da istek gerçek sunucuya geçer. Sistem
servislerinin istekleri her zaman geçer: cihaz kendini internetsiz sanırsa uygulama farklı davranır.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path

from mitmproxy import http
from mitmproxy.exceptions import FlowReadException
from mitmproxy.io import FlowReader

from aegis.core.config import MockMatch, MockMissing
from aegis.core.network import is_system_host, is_tool_host
from aegis.network.chaos import CHAOS_KEY
from aegis.network.recording import RecordedAnswer, RecordedRequest, Recording

MOCK_KEY = "aegis_mock"  # "recording" | "missing"
log = logging.getLogger(__name__)


def recording_parts(path: Path) -> list[Path]:
    """Boyut sınırında bölünmüş kayıt: en eski parçadan (`flows.2.mitm`) yenisine."""
    pattern = re.compile(rf"{re.escape(path.stem)}\.(\d+){re.escape(path.suffix)}")
    older = [(int(m.group(1)), p) for p in path.parent.iterdir() if (m := pattern.fullmatch(p.name))]
    return [p for _, p in sorted(older, reverse=True)] + [path]


def load_recording(path: Path, loosest: MockMatch) -> Recording:
    recording = Recording(loosest)
    for part in recording_parts(path):
        with part.open("rb") as fh:
            try:
                for flow in FlowReader(fh).stream():
                    if isinstance(flow, http.HTTPFlow):
                        _add(recording, flow)
            except FlowReadException as exc:
                # Proxy süreci yazarken öldürüldüyse son akış yarımdır: o ana kadarkiler kullanılır.
                log.warning("%s: kaydın devamı okunamadı: %s", part.name, exc)
    if recording.count == 0:
        raise ValueError(f"{path}: oynatılacak yanıt yok (flows.mitm dosyası değil ya da boş)")
    return recording


def _add(recording: Recording, flow: http.HTTPFlow) -> None:
    if is_tool_host(flow.request.pretty_host) or flow.metadata.get(MOCK_KEY) == "missing":
        return
    note = flow.metadata.get(CHAOS_KEY)
    if note is not None:  # kayıttaki yanıtı kaos bozmuş: sunucunun özgün yanıtı oynatılır
        headers = tuple((name, value) for name, value in note["headers"])
        answer = RecordedAnswer(note["status"], headers, note["body"])
    elif flow.response is None or flow.response.raw_content is None:
        return  # yanıt gelmemiş ya da gövdesi (büyük dosya) saklanmamış
    else:
        pairs = flow.response.headers.items(multi=True)  # type: ignore[no-untyped-call]
        body = flow.response.get_content(strict=False) or b""
        answer = RecordedAnswer(flow.response.status_code, tuple(pairs), body)
    recording.add(_request(flow), answer)


def _request(flow: http.HTTPFlow) -> RecordedRequest:
    request = flow.request
    return RecordedRequest(
        request.method,
        request.pretty_host,
        request.port,
        request.path,
        request.get_content(strict=False) or b"",
    )


class ReplayAddon:
    def __init__(self, recording: Recording, on_missing: MockMissing) -> None:
        self.recording = recording
        self.on_missing = on_missing

    def request(self, flow: http.HTTPFlow) -> None:
        host = flow.request.pretty_host
        if flow.response is not None or is_system_host(host) or is_tool_host(host):
            return
        answer = self.recording.find(_request(flow))
        if answer is not None:
            headers = http.Headers(
                [(k.encode("utf-8"), v.encode("utf-8")) for k, v in answer.clean_headers()]
            )
            flow.response = http.Response.make(answer.status, answer.body, headers)
            flow.metadata[MOCK_KEY] = "recording"
        elif self.on_missing != "passthrough":
            flow.response = http.Response.make(int(self.on_missing), b"", {"content-type": "text/plain"})
            flow.metadata[MOCK_KEY] = "missing"
