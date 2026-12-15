"""Ekranı olmayan bileşenler (A12.3): service, receiver, provider — plan, koşu, bulgu ve rapor (ADR 0028)."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest

from aegis.core.findings import FindingCandidate, FindingCategory, Severity, component_link
from aegis.core.hints import DynamicHints, IntentFilterHint, StaticFinding, StaticLocation, StaticResult
from aegis.core.models import ActionResult, ActionType
from aegis.core.provider_probe import provider_leak
from aegis.core.rundir import RunDir
from aegis.core.severity import SeverityRules
from aegis.engine.component_fuzzer import ComponentFuzzer, describe_input
from aegis.engine.orchestrator import Orchestrator
from aegis.engine.recovery import background_start_refused
from aegis.engine.replay import ReplayPlan, load_script
from aegis.oracles.crash import CrashOracle
from aegis.oracles.provider import ProviderLeakOracle
from aegis.reporting.builder import build_report
from aegis.reporting.html_report import render_html

from .helpers import config, run_fake
from .test_component_fuzzer import APP, hint, setup

RULES = SeverityRules(
    {
        "STAB-CRASH-*": Severity.HIGH,
        "CMP-CRASH-001": Severity.MEDIUM,
        "CMP-PROV-001": Severity.HIGH,
        "STATIC-AND-007": Severity.HIGH,
    }
)
NOTES = hint("com.x.Notes", kind="provider", authorities=("com.x.notes",))
HISTORY = hint("com.x.History", kind="provider", authorities=("com.x.history",))
HINTS = DynamicHints(
    exported_components=(
        hint("com.x.Import", kind="receiver"),
        hint("com.x.Sync", kind="service"),
        hint("com.x.Debug"),
        NOTES,
        HISTORY,
    )
)
MODEL: dict[str, Any] = {
    "app_id": "com.x",
    "start": "main",
    "screens": {
        "main": {"window": "com.x.Main", "elements": [{"id": "a", "goto": "b"}]},
        "b": {"elements": [{"id": "d"}]},
        "debug": {"window": "com.x.Debug", "elements": [{"id": "t", "type": "text", "text": "debug"}]},
    },
    "components": {"com.x.Debug": "debug"},
    "background": {"com.x.Sync": {"missing_extra": "account"}, "com.x.Import": {"missing_extra": "items"}},
    "providers": {
        "com.x.notes": {
            "component": "com.x.Notes",
            "rows": 2,
            "columns": ["_id", "title"],
            "files": "traversal",
        },
        "com.x.history": {"component": "com.x.History", "sql": True},
    },
}


def fuzzer(*components: Any, **cfg: Any) -> ComponentFuzzer:
    return ComponentFuzzer(setup(**cfg), DynamicHints(exported_components=components), APP, 1)


def static_provider(name: str) -> StaticFinding:
    return StaticFinding(
        candidate=FindingCandidate(
            rule_id="STATIC-AND-007",
            title="ContentProvider izin korumasız dışa açık",
            category=FindingCategory.STATIC_SECURITY,
            confidence="confirmed",
            fingerprint_key=f"manifest|{name}",
            description="exported",
            related_seqs=(),
            link_key=component_link(name),
        ),
        location=StaticLocation(file="AndroidManifest.xml", element=f"provider {name}"),
    )


def run(tmp_path: Path, model: dict[str, Any] = MODEL, hints: DynamicHints = HINTS, **kw: Any) -> Any:
    def wire(orch: Orchestrator) -> None:
        orch.static = lambda: StaticResult(
            app=APP, hints=hints, findings=(static_provider("com.x.Notes"), static_provider("com.x.History"))
        )
        orch.component_setup = setup()

    return run_fake(
        tmp_path,
        model,
        cfg=config(duration_s=kw.pop("duration", 300)),
        severity=RULES,
        oracles=[CrashOracle(), ProviderLeakOracle()],
        on_orchestrator=wire,
        **kw,
    )


# ------------------------------------------------------------ plan
def test_every_component_is_tried_once_before_details() -> None:
    """Receiver'lar tümüyle sonda iken yavaş koşularda hiç denenmeden kalıyordu (A12.3 kabulü, X06)."""
    cases = fuzzer(*HINTS.exported_components).cases
    assert [(c.component.removeprefix("com.x."), c.label) for c in cases[:9]] == [
        ("Debug", "empty"),
        ("History", "provider:data:/"),
        ("Notes", "provider:data:/"),
        ("Sync", "empty"),
        ("Import", "empty"),
        ("History", "provider:sql.projection:/"),
        ("History", "provider:file.encoded"),
        ("Notes", "provider:sql.projection:/"),
        ("Notes", "provider:file.encoded"),
    ]
    assert not [c for c in cases if c.kind == "provider" and c.extras]
    assert [c for c in cases if c.kind == "service" and c.extras]


def test_provider_actions_and_settle() -> None:
    cases = {c.label: c.to_action(1500) for c in fuzzer(NOTES).cases}
    query = cases["provider:data:/"]
    assert query.type is ActionType.START_COMPONENT
    assert (query.params["uri"], query.params["op"], query.params["probe"]) == (
        "content://com.x.notes/",
        "query",
        "data",
    )
    assert query.params["settle_ms"] == 0
    assert describe_input(query) == "sorgu `content://com.x.notes/`"
    sql = cases["provider:sql.projection:/"]
    assert sql.params["projection"] == "* FROM sqlite_master --"
    assert describe_input(sql) == "sorgu `content://com.x.notes/`, projection `* FROM sqlite_master --`"
    read = cases["provider:file.encoded"]
    assert (read.params["op"], read.params["marker"]) == ("read", "localhost")
    assert describe_input(read).startswith("okuma `content://com.x.notes/..%2F")
    settle = {c.kind: c.to_action(1500).params["settle_ms"] for c in fuzzer(*HINTS.exported_components).cases}
    assert settle["service"] < 1000  # çöken servis 1 sn sonra yeniden başlar: önce durdurulmalı
    assert settle["activity"] == 1500


def test_known_provider_paths_come_first_and_get_sql_probes() -> None:
    known = hint("com.x.P", kind="provider", authorities=("a.notes",), provider_paths=("notes", "notes/#"))
    uris = [c.provider["uri"] for c in fuzzer(known).cases if c.provider]
    assert uris[0] == "content://a.notes/notes"
    assert "content://a.notes/notes/1" in uris
    probed = {c.provider["uri"] for c in fuzzer(known).cases if c.provider and c.provider["probe"] == "sql"}
    assert probed == {"content://a.notes/notes", "content://a.notes/notes/1"}


def test_provider_without_authority_and_disabled_kinds_are_skipped() -> None:
    f = fuzzer(hint("com.x.P", kind="provider"), hint("com.x.S", kind="service"), include=["provider"])
    assert f.cases == ()
    assert f.skipped == {"no_authority": 1, "disabled": 1}


def test_protected_broadcast_does_not_close_the_receiver() -> None:
    """Sistem yayınını göndermek yasaktır; receiver'ın diğer vakaları yine denenmeli."""
    boot = IntentFilterHint(actions=("android.intent.action.BOOT_COMPLETED",))
    f = fuzzer(hint("com.x.R", kind="receiver", intent_filters=(boot,)))
    case = next(c for c in f.cases if c.action)
    refused = ActionResult(action_id="", ok=False, error_code="COMPONENT_DENIED", started_at=0, ended_at=0)
    f.on_result(case.to_action(0), refused)
    assert f.next_case() is not None


def _finish(f: ComponentFuzzer, label: str, **result: Any) -> None:
    case = next(c for c in f.cases if c.label == label)
    f.on_result(case.to_action(0), ActionResult(action_id="", started_at=0, ended_at=0, **result))


def _left(f: ComponentFuzzer) -> set[str]:
    out = set()
    while (case := f.next_case()) is not None:
        out.add(case.group.rsplit(":", 1)[1])
    return out


def test_proven_leak_closes_only_its_own_group() -> None:
    f = fuzzer(NOTES)
    _finish(f, "provider:data:/", ok=True, achieved={"rows": 2, "columns": ["_id"]})
    assert _left(f) == {"sql", "file"}
    f = fuzzer(NOTES)
    _finish(f, "provider:data:/", ok=True, achieved={"rows": 0, "columns": []})
    _finish(f, "provider:file.encoded", ok=False, error_code="PROVIDER_NO_FILES")
    assert _left(f) == {"data", "sql"}


# ------------------------------------------------------------ kanıt kararı
@pytest.mark.parametrize(
    ("params", "achieved", "channel"),
    [
        ({"op": "query", "probe": "data"}, {"rows": 1, "columns": ["_id"]}, "data"),
        ({"op": "query", "probe": "data"}, {"rows": 0, "columns": []}, None),
        (
            {"op": "query", "probe": "sql"},
            {"rows": 1, "columns": ["type", "name", "tbl_name", "rootpage", "sql"]},
            "sql",
        ),
        ({"op": "query", "probe": "sql"}, {"rows": 1, "columns": ["_id", "name"]}, "data"),
        ({"op": "read", "probe": "file"}, {"chars": 9, "marker_found": True}, "file"),
        ({"op": "read", "probe": "file"}, {"chars": 9, "marker_found": False}, None),
        ({"kind": "activity"}, {"rc": 0}, None),
    ],
)
def test_provider_leak(params: dict[str, Any], achieved: dict[str, Any], channel: str | None) -> None:
    assert provider_leak(params, achieved) == channel


@pytest.mark.parametrize(
    ("raw", "refused"),
    [
        (
            "java.lang.RuntimeException: Unable to start receiver com.x.R\n\tat a.b(X.java:1)\nCaused by: "
            "android.app.BackgroundServiceStartNotAllowedException: Not allowed to start service Intent {}",
            True,
        ),
        ("java.lang.IllegalStateException: Not allowed to start service Intent { cmp=a/.B }: app is", True),
        ("java.lang.IllegalStateException: experimental sync without token", False),
        ("java.lang.RuntimeException: log: Not allowed to start service Intent", False),
        ("", False),
    ],
)
def test_background_start_refused(raw: str, refused: bool) -> None:
    assert background_start_refused({"raw": raw}) is refused


# ------------------------------------------------------------ koşu
def test_all_kinds_are_found_linked_and_reported(tmp_path: Path) -> None:
    result, events, _ = run(tmp_path)
    found = {f.title: f for f in result.findings if not f.rule_id.startswith("STATIC")}
    assert {f.rule_id for f in found.values()} == {"CMP-CRASH-001", "CMP-PROV-001"}
    assert sorted(found) == [
        "Dışa açık bileşen çöktü: Import (java.lang.NullPointerException)",
        "Dışa açık bileşen çöktü: Sync (java.lang.NullPointerException)",
        "Dışa açık provider klasör dışındaki dosyayı açıyor: Notes",
        "Dışa açık provider veri döndürüyor: Notes",
        "Dışa açık provider'da SQL enjeksiyonu: History",
    ]
    data = found["Dışa açık provider veri döndürüyor: Notes"]
    assert data.severity is Severity.HIGH
    assert "2 satır döndü (sütunlar: _id, title)" in data.description
    for finding in found.values():
        assert finding.repro is not None
        assert len(finding.repro.action_ids) == 1

    # Statik belirti ↔ dinamik kanıt: iki yönlü ve yalnızca aynı bileşende.
    by_id = {f.finding_id: f for f in result.findings}
    static = next(f for f in result.findings if "com.x.Notes" in json.dumps(f.model_dump(mode="json")))
    assert {by_id[i].title for i in data.linked} == {
        "ContentProvider izin korumasız dışa açık",
        "Dışa açık provider klasör dışındaki dosyayı açıyor: Notes",
    }
    assert data.finding_id in static.linked or static is data

    report = build_report(RunDir(tmp_path))
    assert {f.finding_id: f.linked for f in report.findings} == {
        f.finding_id: f.linked for f in result.findings
    }
    assert report.components["kinds"]["com.x.Sync"] == "service"
    assert report.components["crashes"] == {
        k: v for k, v in report.components["crashes"].items() if k in {"com.x.Sync", "com.x.Import"}
    }
    html = render_html(report, RunDir(tmp_path))
    assert "Bileşen fazı" in html
    assert "Aynı bileşen:" in html
    # Servis her denemeden sonra durdurulur; bu adım ayrı bir vaka sayılmaz.
    stops = [e for e in events if e.kind == "action_planned" and e.data["action"]["params"].get("stop")]
    assert stops
    assert report.components["cases_by_component"]["com.x.Sync"] == len(stops)


@pytest.mark.parametrize("kind", ["SQL", "veri döndürüyor", "dosyayı açıyor", "Sync", "Import"])
def test_single_action_replay(tmp_path: Path, kind: str) -> None:
    result, _, _ = run(tmp_path)
    target = next(f for f in result.findings if kind in f.title)
    (tmp_path / "r").mkdir()
    replayed, _, _ = run_fake(
        tmp_path / "r",
        MODEL,
        cfg=config(duration_s=60),
        severity=RULES,
        oracles=[CrashOracle(), ProviderLeakOracle()],
        replay=ReplayPlan(script=load_script(tmp_path, target.finding_id)),
    )
    assert replayed.reason == "replay_reproduced"
    assert target.fingerprint in {f.fingerprint for f in replayed.findings}


def test_system_restart_of_crashed_service_is_not_a_new_occurrence(tmp_path: Path) -> None:
    model = {**MODEL, "background": {"com.x.Sync": {"missing_extra": "account", "restarts": True}}}
    hints = DynamicHints(exported_components=(hint("com.x.Sync", kind="service"),))
    result, events, _ = run(tmp_path, model, hints)
    (found,) = [f for f in result.findings if f.rule_id == "CMP-CRASH-001"]
    crashes = [
        e.data.get("ignored")
        for e in events
        if e.kind == "device_event" and e.data["event"]["type"] == "crash_managed"
    ]
    assert crashes.count("service_restart") == crashes.count(None) == found.occurrences
    assert result.components["crashes"] == {"com.x.Sync": found.occurrences}


def test_background_start_refusal_is_reported_as_limitation_only(tmp_path: Path) -> None:
    refused = "android.app.BackgroundServiceStartNotAllowedException"
    model = {
        **MODEL,
        "background": {"com.x.Refresh": {"missing_extra": "x", "exception": refused}},
    }
    hints = DynamicHints(exported_components=(hint("com.x.Refresh", kind="receiver"),))
    result, _, _ = run(tmp_path, model, hints)
    assert [f.rule_id for f in result.findings if "CRASH" in f.rule_id] == []
    assert result.components["system_refusals"] > 0
    assert result.components["crashes"] == {}
    assert any("sistem reddetti" in note for note in build_report(RunDir(tmp_path)).limitations)


def test_short_budget_still_fits_cheap_kinds(tmp_path: Path) -> None:
    """Ekran vakası sığmasa da kalan süreye sığan provider sorgusu denenir; bütçe aşılmaz."""
    result, _, _ = run(tmp_path, duration=45)
    summary = result.components
    assert summary["elapsed_s"] <= summary["budget_s"]
    assert "com.x.Debug" not in summary["launched"]
    assert summary["launched"].get("com.x.History", 0) + summary["launched"].get("com.x.Notes", 0) > 0


@pytest.mark.skipif(
    os.environ.get("AEGIS_TEST_RPC") == "1",
    reason="RPC kipinde yerel FakeDriver metotları test içinde değiştirilemez.",
)
def test_crash_dialog_is_cleared_before_the_next_case(tmp_path: Path) -> None:
    """Sistem çöken süreci diyalog kapanana kadar donuk tutar: ekran okunmadan sonraki istek takılır."""
    frozen: list[bool] = []
    stuck: list[str] = []

    def wire(orch: Orchestrator) -> None:
        orch.static = lambda: StaticResult(app=APP, hints=HINTS)
        orch.component_setup = setup()
        read, perform = orch.driver.get_screen, orch.driver.perform

        def get_screen() -> Any:
            frozen.clear()
            return read()

        def act(action: Any) -> ActionResult:
            kind = action.params.get("kind")
            if frozen and not action.params.get("stop"):
                stuck.append(str(action.params.get("component")))
            result = perform(action)
            if kind in {"service", "receiver"} and not action.params.get("stop"):
                frozen.append(True)
            return result

        orch.driver.get_screen, orch.driver.perform = get_screen, act  # type: ignore[method-assign]

    model = {**MODEL, "background": {k: {"missing_extra": "yok"} for k in ("com.x.Sync", "com.x.Import")}}
    run_fake(tmp_path, model, cfg=config(duration_s=300), severity=RULES, on_orchestrator=wire)
    assert stuck == []


@pytest.mark.skipif(
    os.environ.get("AEGIS_TEST_RPC") == "1",
    reason="RPC kipinde yerel FakeDriver metotları test içinde değiştirilemez.",
)
def test_cold_first_launch_does_not_shrink_the_phase(tmp_path: Path) -> None:
    """Soğuk cihazda ilk başlatma uzun sürer, faz sonundaki yeniden başlatma sürmez: pay ona göre büyümez."""
    ran = []
    for name, cold_s in (("warm", 0.0), ("cold", 0.8)):
        (tmp_path / name).mkdir()

        def wire(orch: Orchestrator, cold_s: float = cold_s) -> None:
            orch.static = lambda: StaticResult(app=APP, hints=HINTS)
            orch.component_setup = setup()
            launch, waits = orch.driver.launch, [cold_s]

            def first_is_slow() -> None:
                if waits:
                    orch.ctx.clock.sleep(waits.pop())
                launch()

            orch.driver.launch = first_is_slow  # type: ignore[method-assign]

        result, _, _ = run_fake(
            tmp_path / name,
            {**MODEL, "launch_cost_ms": 800},
            cfg=config(duration_s=150),
            severity=RULES,
            on_orchestrator=wire,
        )
        assert result.components is not None
        assert result.components["elapsed_s"] <= result.components["budget_s"]
        ran.append(result.components["cases_run"])
    assert ran[0] == ran[1] > 0
