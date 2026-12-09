"""Testler için örnek sözleşme nesneleri (her model en az bir dolu örnekle)."""

from __future__ import annotations

from pathlib import Path

from aegis.core.canary import CanaryHit, CanaryInfo
from aegis.core.events import RunEvent
from aegis.core.findings import (
    Confidence,
    EvidenceKind,
    EvidenceRef,
    Finding,
    FindingCandidate,
    FindingCategory,
    ReproInfo,
    Severity,
)
from aegis.core.hints import ComponentHint, DynamicHints, IntentFilterHint
from aegis.core.models import (
    Action,
    ActionResult,
    ActionType,
    AppInfo,
    Bounds,
    DeviceEvent,
    DeviceEventType,
    DeviceInfo,
    ElementType,
    Locator,
    NetworkMode,
    NetworkSpec,
    Platform,
    PreflightCheck,
    PreflightReport,
    ScreenState,
    TargetSpec,
    TelemetrySnapshot,
    UIElement,
)
from aegis.core.report import Report, ReportRun, ReportSummary
from aegis.core.scope import ScopeConfig

BOUNDS = Bounds(x1=0, y1=100, x2=200, y2=180)
LOCATOR = Locator(
    resource_id="title",
    text="Merhaba",
    class_name="android.widget.TextView",
    structural_path="0/1/0",
    bounds=BOUNDS,
)
ELEMENT = UIElement(
    element_id="e1",
    element_type=ElementType.BUTTON,
    text="Kaydet",
    bounds=BOUNDS,
    clickable=True,
    locator=LOCATOR,
    attributes={"package": "com.aegis.target"},
)
SCREEN = ScreenState(
    screen_hash="s1",
    abstraction_level=2,
    foreground_app="com.aegis.target",
    window_name=".MainActivity",
    is_target_app=True,
    elements=(ELEMENT,),
    captured_at=1.5,
)
ACTION = Action(
    action_id="A000001",
    type=ActionType.RAPID_TAP,
    target=LOCATOR,
    params={"count": 20, "interval_ms": 50},
    origin="stress",
    screen_hash_before="s1",
)
RESULT = ActionResult(
    action_id="A000001",
    ok=True,
    resolved_bounds=BOUNDS,
    resolved_by="resource_id",
    achieved={"intervals_ms": [52, 48, 61]},
    started_at=1.0,
    ended_at=2.1,
)
EVIDENCE = EvidenceRef(
    evidence_id="E000001",
    kind=EvidenceKind.STACKTRACE,
    path="evidence/E000001.txt",
    sha256="0" * 64,
    captured_at=3.0,
    caption="stack",
)
FINDING = Finding(
    finding_id="F-0001",
    fingerprint="abcd" * 4,
    rule_id="STAB-CRASH-001",
    title="Çökme",
    category=FindingCategory.STABILITY,
    severity=Severity.HIGH,
    confidence=Confidence.CONFIRMED,
    description="NPE",
    first_seen_seq=12,
    related_action_ids=("A000001",),
    repro=ReproInfo(master_seed=42, action_ids=("A000001",), replay_command="aegis replay x --until F-0001"),
    evidence=(EVIDENCE,),
    cwe="CWE-476",
)

SAMPLES = [
    BOUNDS,
    LOCATOR,
    ELEMENT,
    SCREEN,
    ACTION,
    RESULT,
    TelemetrySnapshot(
        timestamp=1.0,
        process_alive=True,
        pid=1234,
        in_foreground=True,
        memory_kb=50_000,
        metrics={"java_heap_kb": 1.0},
    ),
    DeviceEvent(
        type=DeviceEventType.CRASH_MANAGED,
        timestamp=2.0,
        pid=1234,
        summary="NPE",
        raw="trace",
        metadata={"tid": 1},
    ),
    TargetSpec(
        artifact_path=Path("app.apk"), platform=Platform.ANDROID, extra_artifacts=(Path("split.apk"),)
    ),
    NetworkSpec(mode=NetworkMode.SYSTEM_PROXY, proxy_host="10.0.2.2", proxy_port=8080),
    AppInfo(
        app_id="com.aegis.target", version_code="1", declared_screens=(".MainActivity",), debuggable=True
    ),
    DeviceInfo(
        platform=Platform.ANDROID,
        device_id="emulator-5554",
        os_version="14",
        api_level=34,
        screen_width=1080,
        screen_height=2400,
        is_emulator=True,
    ),
    PreflightReport(checks=(PreflightCheck(name="adb", ok=True, severity="blocker", detail="ok"),)),
    EVIDENCE,
    FINDING,
    FindingCandidate(
        rule_id="STAB-CRASH-001",
        title="Çökme",
        category=FindingCategory.STABILITY,
        confidence=Confidence.CONFIRMED,
        fingerprint_key="k",
        description="d",
        related_seqs=(1, 2),
        evidence_requests=("screenshot_now",),
        extra={"pid": 1},
    ),
    RunEvent(seq=1, ts=0.0, kind="run_started", data={"master_seed": 42}),
    DynamicHints(
        exported_components=(
            ComponentHint(
                kind="activity",
                name="com.aegis.target.ExportedDebugActivity",
                exported=True,
                permission_protected=False,
                intent_filters=(
                    IntentFilterHint(actions=("android.intent.action.VIEW",), schemes=("notes",)),
                ),
            ),
        ),
        deep_link_patterns=("notes://open/{id}",),
        network_security={"cleartext": ["10.0.2.2"]},
    ),
    CanaryInfo(canary="AGC-7f3a91-0042-x9", kind="password", action_id="A000001"),
    CanaryHit(canary="AGC-7f3a91-0042-x9", start=3, end=21),
    Report(
        run=ReportRun(
            run_id="r1",
            started_at="2026-12-09T10:00:00Z",
            duration_s=300.0,
            mode="standard",
            master_seed=42,
            tool_version="0.1.0",
        ),
        summary=ReportSummary(actions=10, findings_by_severity={Severity.HIGH: 1}),
        findings=(FINDING,),
        limitations=("ağ yakalama kapalıydı",),
    ),
    ScopeConfig.model_validate(
        {
            "authorization": {"statement": "yetkim var", "owner": "Test", "date": "2026-12-08"},
            "network": {"allowed_hosts": ["127.0.0.1:8000"]},
        }
    ),
]
