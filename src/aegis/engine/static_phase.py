"""STATIC fazı — statik analiz sonucunu olay günlüğüne ve bulgulara aktarır (TDD-1 §13, ADR 0025).

Analizör (`static/`) motorun bağımlılığı değildir (K9): orkestratöre ve `aegis static`'e sonucu üreten
bir çağrılabilir (`StaticRunner`) verilir. Her aday bir `static_finding` olayıdır; bulgu yöneticisi
şiddeti atar ve tekilleştirir (`repro` yok). Konum, bulguya `static_location` kanıtı olarak bağlanır.
Olaylara süre yazılmaz (determinizm, ADR 0003); süreler yalnızca konsola/`run.json`'a gider.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

from aegis import __version__
from aegis.core.clock import Clock
from aegis.core.config import RunConfig, config_sha256
from aegis.core.events import EventWriter
from aegis.core.findings import EvidenceKind, Finding
from aegis.core.fingerprint import FINGERPRINT_VERSION
from aegis.core.hints import StaticResult
from aegis.core.models import SCHEMA_VERSION, Platform
from aegis.core.severity import SeverityRules
from aegis.engine.findings_manager import FindingsManager
from aegis.engine.state_machine import RunState, StateMachine
from aegis.evidence.store import EvidenceStore

StaticRunner = Callable[[], StaticResult]
Emit = Callable[[str, dict[str, Any]], int]


def emit_static(
    result: StaticResult,
    emit: Emit,
    findings: FindingsManager,
    clock: Clock,
    store: EvidenceStore | None = None,
) -> list[Finding]:
    new: list[Finding] = []
    for item in result.findings:
        seq = emit(
            "static_finding",
            {
                "candidate": item.candidate.model_dump(mode="json"),
                "location": item.location.model_dump(mode="json"),
            },
        )
        finding = findings.submit(item.candidate, seq, static=True)
        if finding is None:
            continue
        new.append(finding)
        if store is not None:
            body = json.dumps(item.location.model_dump(mode="json"), ensure_ascii=False, indent=1)
            ref = store.put(
                body.encode("utf-8"),
                EvidenceKind.STATIC_LOCATION,
                ext="json",
                captured_at=clock.now(),
                caption=f"{item.location.file} {item.location.element}".strip(),
                pinned=True,
            )
            emit("evidence", {"finding_id": finding.finding_id, "ref": ref.model_dump(mode="json")})
    emit("technical", {"name": "static_summary", **static_summary(result)})
    return new


def static_summary(result: StaticResult) -> dict[str, Any]:
    """Olaya ve rapora giden özet: süre içermez."""
    hints = result.hints
    return {
        "depth": result.depth,
        "complete": result.complete,
        "limitations": list(result.limitations),
        "findings": len(result.findings),
        "app_id": result.app.app_id,
        "version_name": result.app.version_name,
        "exported_components": len(hints.exported_components),
        "deep_link_patterns": list(hints.deep_link_patterns),
        "declared_screens": len(hints.declared_screens),
        "candidate_hosts": list(hints.candidate_hosts),
        "input_constants": len(hints.input_constants),
        "counts": {k: v for k, v in result.stats.items() if not k.endswith("_s")},
        "hints": hints.model_dump(mode="json"),
    }


def run_static_only(
    runner: StaticRunner,
    writer: EventWriter,
    config: RunConfig,
    severity: SeverityRules,
    clock: Clock,
    run_root: Path,
    run_info: dict[str, Any] | None = None,
) -> tuple[StaticResult, list[Finding]]:
    """`aegis static`: cihazsız koşu. Olay akışı dinamik koşuyla aynı sözleşmededir (run_started →
    phase_changed → static_finding/finding/evidence → run_finished), böylece rapor kurucu, HTML, SARIF ve
    `aegis diff` aynen çalışır. `mode: static`."""
    sm = StateMachine()

    def emit(kind: str, data: dict[str, Any]) -> int:
        return writer.emit(kind, data).seq

    def go(target: RunState, **extra: Any) -> None:
        previous = sm.go(target)
        emit("phase_changed", {"from": previous.value, "to": target.value, **extra})

    emit(
        "run_started",
        {
            "master_seed": 0,
            "schema_version": SCHEMA_VERSION,
            "fingerprint_version": FINGERPRINT_VERSION,
            "tool_version": __version__,
            "config_sha256": config_sha256(config),
            "platform": Platform.ANDROID.value,
            "mode": "static",
            "duration_s": 0,
            "strategy": "",
            "oracles": [],
            "capabilities": [],
            "phase_plan": [],
            **(run_info or {}),
        },
    )
    findings = FindingsManager(writer, severity, 0, config.run.max_findings)
    store = (
        EvidenceStore(run_root, int(config.evidence.max_mb * 1024 * 1024), 0)
        if config.evidence.enabled
        else None
    )
    go(RunState.PREFLIGHT)
    result = runner()
    go(RunState.STATIC, app=result.app.model_dump(mode="json"))
    new = emit_static(result, emit, findings, clock, store)
    go(RunState.TEARDOWN)
    go(RunState.REPORT)
    emit(
        "run_finished",
        {
            "reason": "static_complete" if result.complete else "static_partial",
            "actions": 0,
            "findings": len(findings.findings),
            "findings_dropped": findings.dropped,
        },
    )
    return result, new
