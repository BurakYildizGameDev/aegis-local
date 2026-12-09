"""Olay günlüğü (`events.jsonl`) — TDD-2 §5 "Olay Günlüğü Formatı", ADR 0003, ADR 0016.

- Dosya yalnızca eklenir; her satırdan sonra `flush`, her `fsync_every` satırda bir `fsync`.
- `ts` koşu başlangıcından itibaren saniyedir (yazıcıya verilen `Clock`'tan).
- Yazıcı yalnızca `EVENT_KINDS` içindeki türleri kabul eder; okuyucu bilinmeyen türü ve ileri
  sürüm alanlarını uyarıyla atlar (ileri uyumluluk). Araç çöktüyse yarım kalmış SON satır yok sayılır.
"""

from __future__ import annotations

import json
import os
import warnings
from collections.abc import Iterator, Mapping
from pathlib import Path
from types import TracebackType
from typing import Any, Self

from aegis.core.clock import Clock
from aegis.core.models import ContractModel

EVENT_FORMAT_VERSION = 1

EVENT_KINDS: frozenset[str] = frozenset(
    {
        "run_started",
        "phase_changed",
        "screen_observed",
        "action_planned",
        "action_performed",
        "telemetry",
        "device_event",
        "network_flow",
        "static_finding",
        "finding",
        "finding_minimized",
        "recovery",
        "technical",  # aracın kendi durumu; data.name: log_stream_restarted, ui_dump_failed, proxy_died, ...
        "llm_call",
        "run_finished",
    }
)


class RunEvent(ContractModel):
    v: int = EVENT_FORMAT_VERSION
    seq: int  # koşu içinde monoton artan sıra no (1'den başlar)
    ts: float  # koşu başından saniye
    kind: str  # EVENT_KINDS içinden
    data: dict[str, Any]


class EventLogWarning(UserWarning):
    """Okunabilen ama beklenmedik içerik (bilinmeyen tür, ileri sürüm alanı, yarım son satır)."""


class EventLogError(ValueError):
    """Okunamayan olay günlüğü (ör. ortada bozuk satır)."""


class EventWriter:
    """`events.jsonl` yazıcısı. Bağlam yöneticisi olarak kullanılır."""

    def __init__(self, path: Path, clock: Clock, fsync_every: int = 50) -> None:
        if fsync_every < 1:
            raise ValueError("fsync_every >= 1 olmalı")
        self.path = path
        self._clock = clock
        self._t0 = clock.now()
        self._fsync_every = fsync_every
        self._seq = 0
        self._since_fsync = 0
        self._fh = path.open("x", encoding="utf-8", newline="\n")

    @property
    def last_seq(self) -> int:
        return self._seq

    def write(self, kind: str, data: Mapping[str, Any] | None = None) -> int:
        """Bir olay yazar ve sıra numarasını döndürür."""
        if kind not in EVENT_KINDS:
            raise ValueError(f"bilinmeyen olay türü: {kind!r} (EVENT_KINDS'e eklemek ADR gerektirir)")
        if self._fh.closed:
            raise ValueError("kapalı olay günlüğüne yazılamaz")
        event = RunEvent(
            seq=self._seq + 1, ts=round(self._clock.now() - self._t0, 6), kind=kind, data=dict(data or {})
        )
        line = event.model_dump_json()
        self._fh.write(line + "\n")
        self._fh.flush()
        self._seq = event.seq
        self._since_fsync += 1
        if self._since_fsync >= self._fsync_every:
            self._fsync()
        return event.seq

    def _fsync(self) -> None:
        os.fsync(self._fh.fileno())
        self._since_fsync = 0

    def close(self) -> None:
        if not self._fh.closed:
            self._fh.flush()
            self._fsync()
            self._fh.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None
    ) -> None:
        self.close()


_KNOWN_FIELDS = frozenset(RunEvent.model_fields)


class EventReader:
    """`events.jsonl` okuyucusu."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def iter(self) -> Iterator[RunEvent]:
        raw = self.path.read_bytes()
        if not raw:
            return
        lines = raw.split(b"\n")
        trailing_partial = not raw.endswith(b"\n")
        if not trailing_partial:
            lines = lines[:-1]  # son "\n" sonrası boş parça
        last_index = len(lines) - 1
        warned_fields: set[str] = set()
        warned_version = False
        for index, line in enumerate(lines):
            if not line.strip():
                continue
            try:
                obj = json.loads(line)
            except (json.JSONDecodeError, UnicodeDecodeError) as exc:
                if index == last_index and trailing_partial:
                    warnings.warn(
                        f"{self.path}: yarım son satır yok sayıldı (araç kapanırken yazılıyordu)",
                        EventLogWarning,
                        stacklevel=2,
                    )
                    return
                raise EventLogError(f"{self.path}:{index + 1}: bozuk olay satırı: {exc}") from exc
            if not isinstance(obj, dict):
                raise EventLogError(f"{self.path}:{index + 1}: olay bir JSON nesnesi değil")
            version = obj.get("v", EVENT_FORMAT_VERSION)
            if isinstance(version, int) and version > EVENT_FORMAT_VERSION and not warned_version:
                warned_version = True
                warnings.warn(
                    f"{self.path}: olay biçimi v{version}, bu sürüm v{EVENT_FORMAT_VERSION}'i anlar; "
                    "bilinen alanlar okunuyor",
                    EventLogWarning,
                    stacklevel=2,
                )
            extra = set(obj) - _KNOWN_FIELDS
            if extra - warned_fields:
                warned_fields |= extra
                warnings.warn(
                    f"{self.path}: bilinmeyen olay alanları yok sayıldı: {sorted(extra)}",
                    EventLogWarning,
                    stacklevel=2,
                )
            kind = obj.get("kind")
            if kind not in EVENT_KINDS:
                warnings.warn(
                    f"{self.path}:{index + 1}: bilinmeyen olay türü atlandı: {kind!r}",
                    EventLogWarning,
                    stacklevel=2,
                )
                continue
            yield RunEvent.model_validate({k: v for k, v in obj.items() if k in _KNOWN_FIELDS})

    def __iter__(self) -> Iterator[RunEvent]:
        return self.iter()
