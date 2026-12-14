"""AUTHZ fazı — yetkilendirme testinin sonucunu olay günlüğüne ve bulgulara aktarır (ADR 0008).

`run_authz_only`: `aegis authz`, cihazsız koşu (`mode: authz`). Olay akışı `aegis static` ile aynı
sözleşmededir; rapor, HTML, SARIF ve `aegis diff` aynen çalışır.
"""

from __future__ import annotations

import json
from typing import Any

from aegis import __version__
from aegis.core.authz import AuthzCheck, AuthzOutcome, AuthzRunner
from aegis.core.clock import Clock
from aegis.core.config import RunConfig, config_sha256
from aegis.core.events import EventWriter, RunEvent
from aegis.core.findings import EvidenceKind, EvidenceRef, Finding
from aegis.core.fingerprint import FINGERPRINT_VERSION
from aegis.core.models import SCHEMA_VERSION, AppInfo, Platform
from aegis.core.severity import SeverityRules
from aegis.engine.findings_manager import FindingsManager
from aegis.engine.state_machine import RunState, StateMachine
from aegis.evidence.store import EvidenceStore
from aegis.oracles.network.authz import candidate_for


def put_check(store: EvidenceStore, check: dict[str, Any], captured_at: float) -> EvidenceRef:
    """Bulgunun kanıtı: A, B ve kimliksiz yanıtlar yan yana (maskeli)."""
    return store.put(
        json.dumps(check, ensure_ascii=False, indent=1).encode("utf-8"),
        EvidenceKind.NETWORK_FLOW,
        ext="json",
        captured_at=captured_at,
        caption=f"yetkilendirme: {check['method']} {check['path_template']} — {check['reason']}",
        pinned=True,
    )


def run_authz_only(
    runner: AuthzRunner,
    writer: EventWriter,
    config: RunConfig,
    severity: SeverityRules,
    clock: Clock,
    store: EvidenceStore | None,
    app: AppInfo | None,
    run_info: dict[str, Any],
) -> tuple[AuthzOutcome, list[Finding]]:
    sm = StateMachine()

    def emit(kind: str, data: dict[str, Any]) -> RunEvent:
        return writer.emit(kind, data)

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
            "mode": "authz",
            "duration_s": 0,
            "strategy": "",
            "oracles": ["AuthzOracle"],
            "capabilities": [],
            "phase_plan": [],
            **run_info,
        },
    )
    findings = FindingsManager(writer, severity, 0, config.run.max_findings)
    go(RunState.PREFLIGHT)
    go(RunState.AUTHZ, **({"app": app.model_dump(mode="json")} if app is not None else {}))
    reason, summary, outcome = "authz_complete", {}, AuthzOutcome()
    try:
        outcome = runner.run(lambda: False)
        summary = outcome.summary
        for check in outcome.checks:
            _record(check, emit, findings, clock, store)
    except KeyboardInterrupt:
        reason = "interrupted"
    except Exception as exc:
        reason = "error"
        emit("technical", {"name": "engine_error", "error": f"{type(exc).__name__}: {exc}"[:500]})
        raise
    finally:
        go(RunState.TEARDOWN)
        go(RunState.REPORT)
        emit(
            "run_finished",
            {
                "reason": reason,
                "actions": 0,
                "findings": len(findings.findings),
                "findings_dropped": findings.dropped,
                "network": {"authz": summary} if summary else None,
            },
        )
    return outcome, list(findings.findings)


def _record(
    check: AuthzCheck, emit: Any, findings: FindingsManager, clock: Clock, store: EvidenceStore | None
) -> None:
    data = check.model_dump(mode="json")
    event: RunEvent = emit("authz_check", data)
    candidate = candidate_for(check, event.seq)
    finding = findings.submit(candidate, event.seq, static=True) if candidate is not None else None
    if finding is not None and store is not None:
        ref = put_check(store, data, clock.now())
        emit("evidence", {"finding_id": finding.finding_id, "ref": ref.model_dump(mode="json")})
