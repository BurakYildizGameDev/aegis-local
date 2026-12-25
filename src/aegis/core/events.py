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
from contextlib import suppress
from pathlib import Path
from types import TracebackType
from typing import Any, Self

from pydantic import ValidationError
from pydantic_core import PydanticSerializationError

from aegis.core.clock import Clock
from aegis.core.models import ContractModel
from aegis.core.text import clean_data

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
        "evidence",  # (A9) bulguya bağlanan kanıt: data.finding_id, data.ref (EvidenceRef)
        "authz_check",  # (A15) bir uç noktanın yetkilendirme sonucu: data = AuthzCheck (ADR 0008)
        "storage_scan",  # (A7) uygulama depolaması taraması: data.trigger, data.scan (StorageScan)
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

    @property
    def started_at(self) -> float:
        """Olay zamanlarının (`ts`) sıfırı, `Clock` ekseninde."""
        return self._t0

    def write(self, kind: str, data: Mapping[str, Any] | None = None) -> int:
        """Bir olay yazar ve sıra numarasını döndürür."""
        return self.emit(kind, data).seq

    def emit(self, kind: str, data: Mapping[str, Any] | None = None) -> RunEvent:
        """Bir olay yazar ve dosyaya yazılanın AYNISI olan `RunEvent`'i döndürür (oracle'lara verilir)."""
        if kind not in EVENT_KINDS:
            raise ValueError(f"bilinmeyen olay türü: {kind!r} (EVENT_KINDS'e eklemek ADR gerektirir)")
        if self._fh.closed:
            raise ValueError("kapalı olay günlüğüne yazılamaz")
        event = RunEvent(
            seq=self._seq + 1, ts=round(self._clock.now() - self._t0, 6), kind=kind, data=dict(data or {})
        )
        try:
            line = event.model_dump_json()
        except PydanticSerializationError:  # yarım vekil karakter: bir uygulama metni koşuyu düşürmemeli
            event = event.model_copy(update={"data": clean_data(event.data)})
            line = event.model_dump_json()
        self._fh.write(line + "\n")
        self._fh.flush()
        self._seq = event.seq
        self._since_fsync += 1
        if self._since_fsync >= self._fsync_every:
            self._fsync()
        return event

    def _fsync(self) -> None:
        # Satır zaten işletim sistemine yazıldı; diske işlenmesi yalnız elektrik kesintisine karşıdır. Disk
        # geçici olarak reddederse koşu düşmez, sonraki turda yeniden denenir. (Windows hep EBADF der.)
        with suppress(OSError):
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


# Koşu bittikten SONRA günlüğe eklenebilen olaylar (ADR 0024): `aegis minimize` sonucu. Koşu yine
# "bitmiş" sayılır; rapor bunları da okur.
POST_RUN_KINDS: frozenset[str] = frozenset({"finding_minimized"})


def append_annotation(path: Path, kind: str, data: Mapping[str, Any]) -> RunEvent:
    """Bitmiş bir koşunun günlüğüne koşu sonrası olay ekler. Sıra numarası devam eder; zaman damgası
    son olayınki kalır (duvar saati olaylara yazılmaz, A2 determinizm sözleşmesi)."""
    if kind not in POST_RUN_KINDS:
        raise ValueError(f"koşu sonrası eklenemeyen olay türü: {kind!r}")
    last: RunEvent | None = None
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                last = RunEvent.model_validate_json(line)
    if last is None or (last.kind != "run_finished" and last.kind not in POST_RUN_KINDS):
        raise EventLogError(f"{path}: koşu bitmemiş (son olay run_finished değil)")
    event = RunEvent(seq=last.seq + 1, ts=last.ts, kind=kind, data=dict(data))
    with path.open("a", encoding="utf-8", newline="\n") as fh:
        fh.write(event.model_dump_json() + "\n")
        fh.flush()
        os.fsync(fh.fileno())
    return event


_KNOWN_FIELDS = frozenset(RunEvent.model_fields)


class EventReader:
    """`events.jsonl` okuyucusu."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def iter(self) -> Iterator[RunEvent]:
        """Dosyayı satır satır okur (uzun koşuların günlüğü belleğe alınmaz)."""
        warned_fields: set[str] = set()
        warned_version = False
        with self.path.open("rb") as fh:
            for index, line in enumerate(fh):
                lineno = index + 1
                if not line.strip():
                    continue
                try:
                    obj = json.loads(line)
                except (json.JSONDecodeError, UnicodeDecodeError) as exc:
                    if not line.endswith(b"\n"):  # sonu "\n" ile bitmeyen satır yalnızca son satır olabilir
                        warnings.warn(
                            f"{self.path}: yarım son satır yok sayıldı (araç kapanırken yazılıyordu)",
                            EventLogWarning,
                            stacklevel=2,
                        )
                        return
                    raise EventLogError(f"{self.path}:{lineno}: bozuk olay satırı: {exc}") from exc
                if not isinstance(obj, dict):
                    raise EventLogError(f"{self.path}:{lineno}: olay bir JSON nesnesi değil")
                event = self._parse(obj, lineno, warned_fields, warned_version)
                warned_version = warned_version or obj.get("v", EVENT_FORMAT_VERSION) != EVENT_FORMAT_VERSION
                if event is not None:
                    yield event

    def _parse(
        self, obj: dict[str, Any], lineno: int, warned_fields: set[str], warned_version: bool
    ) -> RunEvent | None:
        """Tek satırı doğrular; bilinmeyen türde None (uyarıyla). `warned_fields` yerinde güncellenir."""
        version = obj.get("v", EVENT_FORMAT_VERSION)
        if isinstance(version, int) and version > EVENT_FORMAT_VERSION and not warned_version:
            warnings.warn(
                f"{self.path}: olay biçimi v{version}, bu sürüm v{EVENT_FORMAT_VERSION}'i anlar; "
                "bilinen alanlar okunuyor",
                EventLogWarning,
                stacklevel=3,
            )
        extra = set(obj) - _KNOWN_FIELDS
        if extra - warned_fields:
            warned_fields |= extra
            warnings.warn(
                f"{self.path}: bilinmeyen olay alanları yok sayıldı: {sorted(extra)}",
                EventLogWarning,
                stacklevel=3,
            )
        kind = obj.get("kind")
        if kind not in EVENT_KINDS:
            warnings.warn(
                f"{self.path}:{lineno}: bilinmeyen olay türü atlandı: {kind!r}",
                EventLogWarning,
                stacklevel=3,
            )
            return None
        try:
            return RunEvent.model_validate({k: v for k, v in obj.items() if k in _KNOWN_FIELDS})
        except ValidationError as exc:
            raise EventLogError(f"{self.path}:{lineno}: geçersiz olay: {exc}") from exc

    def __iter__(self) -> Iterator[RunEvent]:
        return self.iter()
