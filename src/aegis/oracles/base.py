"""Oracle arayüzü — TDD-2 §5 "Oracle Arayüzü", ADR 0006.

"Oracle" neyin bulgu sayılacağına karar veren bileşendir: payload göndermek bulgu üretmez,
bulguyu oracle üretir. Oracle şiddet BELİRLEMEZ; yalnızca `rule_id` + `confidence` içeren
`FindingCandidate` döndürür.

Oracle'lar motoru import edemez (`oracles → engine` yasak); motora ihtiyaç duydukları her şey
`OracleContext` ve `CanaryLookup` protokolleriyle verilir.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import ClassVar, Protocol

from aegis.core.canary import CanaryHit, CanaryInfo
from aegis.core.clock import Clock
from aegis.core.config import RunConfig
from aegis.core.events import RunEvent
from aegis.core.findings import FindingCandidate
from aegis.core.models import Action, Capability


class CanaryLookup(Protocol):
    """(v2.1) Canary sorgusu için dar arayüz; `engine/canary.py` CanaryRegistry yapısal olarak karşılar."""

    def find(self, text: str) -> list[CanaryHit]: ...

    def info(self, canary: str) -> CanaryInfo | None: ...


class OracleContext(Protocol):
    @property
    def config(self) -> RunConfig: ...

    @property
    def clock(self) -> Clock: ...

    @property
    def app_id(self) -> str | None:
        """Hedef uygulama kimliği (A2): uygulamaya ait stack frame'lerini seçmek için."""
        ...

    def recent_events(self, kinds: set[str], window_s: float) -> list[RunEvent]: ...

    def recent_actions(self, n: int) -> list[Action]: ...

    def canary_registry(self) -> CanaryLookup: ...


class Oracle(ABC):
    rule_ids: ClassVar[tuple[str, ...]]
    required_capabilities: ClassVar[frozenset[Capability]] = frozenset()

    @abstractmethod
    def on_event(self, ctx: OracleContext, event: RunEvent) -> list[FindingCandidate]: ...

    def finalize(self, ctx: OracleContext) -> list[FindingCandidate]:
        """Koşu sonunda trend tabanlı kararlar (bellek sızıntısı vb.) için."""
        return []
