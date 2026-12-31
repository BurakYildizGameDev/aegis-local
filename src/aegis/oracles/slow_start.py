"""PERF-START-001: soğuk uygulama açılışlarını ölçer."""

from __future__ import annotations

from aegis.core.events import RunEvent
from aegis.core.findings import Confidence, FindingCandidate, FindingCategory
from aegis.oracles.base import Oracle, OracleContext


class SlowStartOracle(Oracle):
    """Soğuk açılışların ortancası beş saniyeyi aşarsa bulgu üretir."""

    rule_ids = ("PERF-START-001",)

    def __init__(self) -> None:
        self._measurements: list[tuple[int, int]] = []

    def on_event(self, ctx: OracleContext, event: RunEvent) -> list[FindingCandidate]:
        if event.kind == "technical" and event.data.get("name") == "app_start":
            state = event.data.get("state")
            total = event.data.get("total_ms")
            if state == "COLD" and isinstance(total, int):
                self._measurements.append((event.seq, total))
        return []

    def finalize(self, ctx: OracleContext) -> list[FindingCandidate]:
        values = [value for _, value in self._measurements]
        if len(values) < 2 or (len(values) == 2 and min(values) < 5000):
            return []  # iki ölçümde ortanca tek sıçramadan etkilenir: ikisi de yavaş olmalı
        ordered = sorted(values)
        middle = len(ordered) // 2
        median_ms = ordered[middle] if len(ordered) % 2 else (ordered[middle - 1] + ordered[middle]) / 2
        if median_ms < 5000:
            return []
        return [
            FindingCandidate(
                rule_id="PERF-START-001",
                title=f"Uygulama soğuk açılışı yavaş ({median_ms / 1000:.1f} sn ortanca)",
                category=FindingCategory.PERFORMANCE,
                confidence=Confidence.POSSIBLE,
                fingerprint_key="slow-start",
                description=(
                    f"{len(values)} soğuk açılış ölçüldü; en hızlı {min(values)} ms, "
                    f"en yavaş {max(values)} ms. Emülatör telefondan yavaştır; gerçek cihazda "
                    "açılış daha kısa sürebilir."
                ),
                related_seqs=tuple(seq for seq, _ in self._measurements),
                evidence_requests=(),
                extra={"measurements_ms": values},
            )
        ]
