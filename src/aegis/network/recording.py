"""Çevrimdışı oynatmanın kaydı: hangi isteğe hangi yanıt — TDD-1 §14.4, ADR 0033. mitmproxy'den bağımsız.

Anahtar kademelidir: önce birebir aynı istek aranır, bulunamazsa sırayla gövde, sorgu ve yol ayrıntısı
bırakılır. `match` en gevşek kademeyi belirler. Aynı anahtarın yanıtları kayıttaki sırayla verilir (önce boş,
sonra dolu gelen liste gibi); sonuncusu yinelenir.
"""

from __future__ import annotations

import hashlib
from collections.abc import Hashable, Iterator
from dataclasses import dataclass, field

from aegis.core.config import MockMatch
from aegis.network.endpoint_map import template_path
from aegis.network.flow_model import Headers, urlsplit_target

LEVELS: tuple[MockMatch, ...] = ("body", "query", "path", "template")  # sıkıdan gevşeğe
# Gövde çözülmüş saklanır; bu başlıklar artık onu anlatmaz.
_STALE_HEADERS = frozenset({"content-encoding", "content-length", "transfer-encoding", "connection"})


@dataclass(frozen=True)
class RecordedRequest:
    method: str
    host: str
    port: int
    target: str  # yol + sorgu
    body: bytes = b""

    def keys(self, loosest: MockMatch) -> Iterator[Hashable]:
        path, query = urlsplit_target(self.target)
        base = (self.method.upper(), self.host.lower(), self.port)
        arguments = tuple(sorted(query.split("&"))) if query else ()
        digest = hashlib.sha256(self.body).hexdigest()
        details = {
            "body": (path, arguments, digest),
            "query": (path, arguments),
            "path": (path,),
            "template": (template_path(path),),
        }
        for level in LEVELS[: LEVELS.index(loosest) + 1]:
            yield (level, *base, *details[level])


@dataclass(frozen=True)
class RecordedAnswer:
    status: int
    headers: Headers
    body: bytes

    def clean_headers(self) -> Headers:
        return tuple((k, v) for k, v in self.headers if k.lower() not in _STALE_HEADERS)


@dataclass
class _Track:
    answers: list[RecordedAnswer] = field(default_factory=list)
    position: int = 0


class Recording:
    def __init__(self, loosest: MockMatch = "template") -> None:
        self.loosest = loosest
        self._tracks: dict[Hashable, _Track] = {}
        self.count = 0

    def add(self, request: RecordedRequest, answer: RecordedAnswer) -> None:
        self.count += 1
        for key in request.keys(self.loosest):
            self._tracks.setdefault(key, _Track()).answers.append(answer)

    def find(self, request: RecordedRequest) -> RecordedAnswer | None:
        for key in request.keys(self.loosest):
            track = self._tracks.get(key)
            if track is not None:
                answer = track.answers[track.position]
                track.position = min(track.position + 1, len(track.answers) - 1)
                return answer
        return None
