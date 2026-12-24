"""COMPONENTS fazı (A12): plan, bütçe, çökme bağlama, replay — fake sürücüyle (ADR 0026)."""

from __future__ import annotations

from itertools import pairwise
from pathlib import Path
from typing import Any

import pytest

from aegis.cli.commands.run import component_lines, component_setup
from aegis.core.clock import FakeClock
from aegis.core.config import RunConfig
from aegis.core.errors import ConfigError
from aegis.core.events import RunEvent
from aegis.core.findings import Severity
from aegis.core.hints import ComponentHint, DynamicHints, IntentFilterHint, StaticResult
from aegis.core.models import Action, ActionResult, ActionType, AppInfo
from aegis.core.rundir import RunDir
from aegis.core.severity import SeverityRules
from aegis.engine.budget import Budget
from aegis.engine.component_fuzzer import (
    ComponentCase,
    ComponentFuzzer,
    ComponentSetup,
    ExtraDictionary,
    describe_input,
    load_extra_dictionary,
)
from aegis.engine.orchestrator import Orchestrator
from aegis.engine.payloads import default_payload_dir
from aegis.engine.replay import ReplayPlan, load_script
from aegis.reporting.builder import LIMITATION_COMPONENTS_SCOPE, LIMITATION_NO_COMPONENTS, build_report

from .helpers import config, run_fake

RULES = SeverityRules({"STAB-CRASH-*": Severity.HIGH, "CMP-CRASH-001": Severity.MEDIUM})
DICT = ExtraDictionary.model_validate(
    {
        "keys": ["id", "user_id"],
        "mutations": [
            {"id": "string.empty", "type": "string", "value": ""},
            {"id": "string.long", "type": "string", "value": "A", "repeat": 10000},
            {"id": "int.max", "type": "int", "value": 2147483647},
        ],
        "links": {
            "segments": [{"id": "segment.word", "value": "abc"}, {"id": "segment.long", "pad": 10000}],
            "queries": [
                {"id": "query.redirect", "value": "next={redirect}"},
                {"id": "query.malformed", "value": "=&%"},
            ],
        },
        "provider": {
            "paths": [""],
            "queries": [{"id": "sql.projection", "projection": "* FROM sqlite_master --"}],
            "reads": [{"id": "file.encoded", "path": "..%2Fsystem%2Fetc%2Fhosts"}],
            "marker": "localhost",
        },
    }
)
APP = AppInfo(app_id="com.x", launcher_entry="com.x.Main")
MODEL: dict[str, Any] = {
    "app_id": "com.x",
    "start": "main",
    "screens": {
        "main": {"window": "com.x.Main", "elements": [{"id": "a", "goto": "b"}, {"id": "c"}]},
        "b": {"elements": [{"id": "d"}]},
        "debug": {"window": "com.x.Debug", "elements": [{"id": "t", "type": "text", "text": "debug"}]},
        "share": {"window": "com.x.Share", "elements": [{"id": "s", "type": "text", "text": "share"}]},
    },
    "components": {"com.x.Debug": "debug", "com.x.Share": "share"},
    "bugs": [
        {
            "when": {"screen": "debug", "component_missing_extra": "user_id"},
            "then": "crash_managed",
            "exception": "java.lang.NullPointerException",
        }
    ],
}


def hint(name: str, kind: Any = "activity", protected: bool = False, **kw: Any) -> ComponentHint:
    return ComponentHint(kind=kind, name=name, exported=True, permission_protected=protected, **kw)


HINTS = DynamicHints(exported_components=(hint("com.x.Share"), hint("com.x.Debug"), hint("com.x.Main")))


def setup(**components: Any) -> ComponentSetup:
    cfg = RunConfig.model_validate({"platform": {"android": {"components": components}}})
    return ComponentSetup(cfg.platform.android.components, DICT, ("androidx.",))


def fuzzer(hints: DynamicHints = HINTS, seed: int = 1, **components: Any) -> ComponentFuzzer:
    return ComponentFuzzer(setup(**components), hints, APP, seed)


def run(tmp_path: Path, duration: int = 300, hints: DynamicHints = HINTS, **kw: Any) -> Any:
    def wire(orch: Orchestrator) -> None:
        orch.static = lambda: StaticResult(app=APP, hints=hints)
        orch.component_setup = kw.pop("components", None) or setup()

    return run_fake(
        tmp_path,
        kw.pop("model", MODEL),
        cfg=config(duration_s=duration),
        severity=RULES,
        on_orchestrator=wire,
    )


# ------------------------------------------------------------ sözlük
def test_shipped_dictionary_is_valid() -> None:
    shipped = load_extra_dictionary(default_payload_dir() / "intent_extras.yaml")
    assert "user_id" in shipped.keys
    assert {m.type for m in shipped.mutations} == {
        "string",
        "int",
        "long",
        "float",
        "bool",
        "uri",
        "string_array",
        "null",
    }


PROVIDER = "\nprovider: {queries: [{id: q}], reads: [{id: r, path: p}], marker: m}"
TAIL = "\nlinks: {segments: [{id: a}]}" + PROVIDER
HEAD = "keys: [a]\nmutations: [{id: a, type: 'null'}]\nlinks: {segments: [{id: a}]}\n"


@pytest.mark.parametrize(
    "text",
    [
        "keys: [",
        "keys: []\nmutations: [{id: a, type: 'null'}]" + TAIL,
        "keys: [a, a]\nmutations: [{id: a, type: 'null'}]" + TAIL,
        "keys: [a]\nmutations: []" + TAIL,
        "keys: [a]\nmutations: [{id: a, type: 'null'}, {id: a, type: 'null'}]" + TAIL,
        "keys: [a]\nmutations: [{id: a, type: int, value: 2147483648}]" + TAIL,
        "keys: [a]\nmutations: [{id: a, type: 'null'}]",
        "keys: [a]\nmutations: [{id: a, type: 'null'}]\nlinks: {segments: []}" + PROVIDER,
        "keys: [a]\nmutations: [{id: a, type: 'null'}]\nlinks: {segments: [{id: a}, {id: a}]}" + PROVIDER,
        "keys: [a]\nmutations: [{id: a, type: 'null'}]\nlinks: {segments: [{id: a, pad: 99999}]}" + PROVIDER,
        HEAD + "provider: {queries: [], reads: [{id: r, path: p}], marker: m}",
        HEAD + "provider: {queries: [{id: q}], reads: [{id: q, path: p}], marker: m}",
        HEAD + "provider: {queries: [{id: q}], reads: [{id: r, path: p}], marker: ''}",
        HEAD + 'provider: {queries: [{id: q, where: "\\0"}], reads: [{id: r, path: p}], marker: m}',
    ],
)
def test_bad_dictionary_is_config_error(tmp_path: Path, text: str) -> None:
    path = tmp_path / "x.yaml"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(ConfigError):
        load_extra_dictionary(path)
    with pytest.raises(ConfigError):
        load_extra_dictionary(tmp_path / "yok.yaml")


def test_cli_composition_uses_config() -> None:
    made = component_setup(RunConfig())
    assert made.config.budget_ratio == 0.10
    assert "androidx." in made.library_prefixes


# ------------------------------------------------------------ plan
def test_targets_filtering_and_order() -> None:
    hints = DynamicHints(
        exported_components=(
            hint("androidx.compose.PreviewActivity"),
            hint("com.x.Z"),
            hint("com.x.A"),
            hint("com.x.Guarded", protected=True),
            hint("com.x.S", kind="service"),
            hint("com.x.P", kind="provider"),
        )
    )
    f = fuzzer(hints, include=["activity", "service"])
    names = ["com.x.A", "com.x.Z", "com.x.S", "androidx.compose.PreviewActivity"]
    assert [t.name for t in f.targets] == names
    assert f.skipped == {"permission_protected": 1, "disabled": 1}


def test_plan_puts_empty_then_filters_then_interleaved_extras() -> None:
    filters = (
        IntentFilterHint(
            actions=("android.intent.action.MAIN",), categories=("android.intent.category.LAUNCHER",)
        ),
        IntentFilterHint(actions=("a.SEND",), categories=("c.DEFAULT",), mime_types=("image/*",)),
        IntentFilterHint(actions=("a.VIEW",), schemes=("notes",)),  # deep link: A12.2
    )
    hints = DynamicHints(
        exported_components=(hint("com.x.Main", intent_filters=filters), hint("com.x.A"), hint("com.x.B"))
    )
    cases = fuzzer(hints).cases
    assert [(c.component, c.label) for c in cases[:3]] == [
        ("com.x.A", "empty"),
        ("com.x.B", "empty"),
        ("com.x.Main", "filter:a.SEND"),
    ]
    assert (cases[2].categories, cases[2].mime_type) == (("c.DEFAULT",), "image/png")
    assert [c.component for c in cases[3:6]] == ["com.x.A", "com.x.B", "com.x.Main"]
    assert fuzzer(hints).cases == cases  # aynı tohum → aynı plan
    assert fuzzer(hints, seed=2).cases != cases


def test_known_keys_and_long_values() -> None:
    hints = DynamicHints(exported_components=(hint("com.x.A", extra_keys=("note", "owner")),))
    cases = {c.label: c for c in fuzzer(hints).cases}
    assert [e.key for e in cases["extras:string.empty:*"].extras] == ["note", "owner"]
    # uzun değer her bilinen anahtara ayrı ayrı (toplam komut uzunluğu sınırı)
    assert {"extras:string.long:note", "extras:string.long:owner"} <= set(cases)
    mixed = next(c for label, c in cases.items() if label.startswith("extras:int.max:") and "+valid" in label)
    assert mixed.extras[0].type == "int"
    assert mixed.extras[1].value == "1"
    unknown = fuzzer(DynamicHints(exported_components=(hint("com.x.A"),))).cases
    assert len([c for c in unknown if "string.long" in c.label]) == 1


def test_repeated_crash_and_denied_component_are_skipped() -> None:
    f = fuzzer(max_same_crash=2)
    for _ in range(2):
        f.on_crash("com.x.Debug", "start", "NPE")
    denied = ComponentCase("com.x.Share", "activity", "empty").to_action(0)
    f.on_result(
        denied, ActionResult(action_id="", ok=False, error_code="COMPONENT_DENIED", started_at=0, ended_at=0)
    )
    rest = []
    while (case := f.next_case()) is not None:
        rest.append(case.component)
    assert set(rest) == {"com.x.Main"}
    summary = f.summary()
    assert summary["errors"] == {"COMPONENT_DENIED": 1}
    assert summary["skipped_repeat"] == len(f.cases) - len(rest)


def test_describe_input() -> None:
    def describe(**params: Any) -> str:
        return describe_input(
            Action(action_id="", type=ActionType.START_COMPONENT, params=params, origin="static")
        )

    assert describe() == "extra'sız başlatma"
    case = next(c for c in fuzzer().cases if c.label == "extras:int.max:*")
    text = describe(**{**case.to_action(0).params, "action": "a.X"})
    assert text == "aksiyon a.X; extra'lar: id=2147483647 (int), user_id=2147483647 (int)"
    many = [{"key": f"k{i}", "type": "null"} for i in range(8)]
    assert describe(extras=many).endswith("ve 2 extra daha")


# ------------------------------------------------------------ bütçe
def test_budget_component_slot_and_rebase() -> None:
    clock = FakeClock()
    cfg = config(duration_s=100, phase_ratios={"explore": 0.5, "fuzz": 0.5})
    budget = Budget(cfg, clock)
    assert not budget.component_fits(0)
    assert budget.begin_components(0.1) == 10
    assert budget.component_fits(10)
    clock.sleep(4)
    assert budget.component_fits(6)
    assert not budget.component_fits(6.1)
    budget.rebase()
    assert [s.duration_s for s in budget.plan] == [48, 48]  # kullanılmayan 6 sn diğer fazlara kaldı
    clock.sleep(48)
    phase = budget.advance_phase()
    assert phase is not None
    assert phase.value == "fuzz"


# ------------------------------------------------------------ orkestratör
def phases(events: list[RunEvent]) -> list[tuple[str, float]]:
    return [(e.data["to"], e.ts) for e in events if e.kind == "phase_changed"]


def test_component_crash_is_found_and_bound_to_case(tmp_path: Path) -> None:
    result, events, orch = run(tmp_path)
    found = next(f for f in result.findings if f.rule_id == "CMP-CRASH-001")
    assert "Debug" in found.title
    assert "NullPointerException" in found.title
    assert "extra'sız başlatma" in found.description
    assert found.severity is Severity.MEDIUM
    assert found.repro is not None
    assert len(found.repro.action_ids) == 1  # tek başlatma yeter
    planned = {e.data["action"]["action_id"]: e.data["action"] for e in events if e.kind == "action_planned"}
    first = Action.model_validate(planned[found.repro.action_ids[0]])
    assert first.params["component"] == "com.x.Debug"
    assert not [f for f in result.findings if f.rule_id.startswith("STAB-CRASH")]

    order = phases(events)
    names = [n for n, _ in order]
    assert names.index("components") < names.index("explore")
    start = next(ts for n, ts in order if n == "components")
    end = next(ts for n, ts in order if n == "explore")
    assert end - start <= 30  # %10 bütçe, yeniden başlatma dahil
    assert result.components is not None
    assert result.components["elapsed_s"] <= result.components["budget_s"] == 30
    assert result.components["launched"]["com.x.Share"] >= 1
    assert component_lines(result.components)[0].startswith("  bileşen: 3 hedef")
    # bileşen vakaları keşif grafiğine kenar, bellek trendine örnek eklemez
    assert not [sig for _, sig in orch.graph.edges if "start_component" in sig]
    assert not [e for e in events if e.kind == "telemetry" and start <= e.ts < end]


def test_cleanup_back_only_without_crash(tmp_path: Path) -> None:
    _, events, _ = run(tmp_path)
    actions = [e.data["action"] for e in events if e.kind == "action_planned"]
    for current, following in pairwise(actions):
        if current["type"] != "start_component" or current["params"]["component"] == "com.x.Main":
            continue
        keys = {e["key"] for e in current["params"].get("extras", ())}
        crashed = current["params"]["component"] == "com.x.Debug" and "user_id" not in keys
        assert bool(following.get("params", {}).get("component_cleanup")) is not crashed


def test_same_seed_same_events(tmp_path: Path) -> None:
    for name in ("a", "b"):
        (tmp_path / name).mkdir()
        run(tmp_path / name)
    a, b = ((tmp_path / n / "events.jsonl").read_bytes() for n in ("a", "b"))
    assert a == b


@pytest.mark.parametrize(
    "components", [setup(enabled=False), setup(budget_ratio=0), setup(include=["service"])]
)
def test_phase_is_skipped(tmp_path: Path, components: ComponentSetup) -> None:
    _, events, _ = run(tmp_path, duration=30, components=components)
    assert "components" not in [n for n, _ in phases(events)]
    assert LIMITATION_NO_COMPONENTS in build_report(RunDir(tmp_path)).limitations


def test_phase_is_skipped_when_budget_too_small(tmp_path: Path) -> None:
    result, _, _ = run(tmp_path, duration=20)  # 2 sn: tek vaka sığmaz
    assert result.components is not None
    assert result.components["cases_run"] == 0


def test_report_notes_untested_cases(tmp_path: Path) -> None:
    run(tmp_path, duration=100)
    notes = build_report(RunDir(tmp_path)).limitations
    assert LIMITATION_COMPONENTS_SCOPE in notes
    assert any("bütçesi" in n and "denenmedi" in n for n in notes)


def test_later_ui_crash_is_not_a_component_crash(tmp_path: Path) -> None:
    model = {
        **MODEL,
        "bugs": [
            {"when": {"screen": "main", "tap": "c"}, "then": "crash_managed", "exception": "java.lang.X"}
        ],
    }
    result, _, _ = run(tmp_path, model=model)
    assert {f.rule_id for f in result.findings} == {"STAB-CRASH-001"}


def test_component_crash_replays_with_same_fingerprint(tmp_path: Path) -> None:
    result, _, _ = run(tmp_path)
    found = next(f for f in result.findings if f.rule_id == "CMP-CRASH-001")
    script = load_script(tmp_path, found.finding_id)
    assert len(script.steps) == 1
    (tmp_path / "r").mkdir()
    replayed, _, _ = run_fake(
        tmp_path / "r", MODEL, cfg=config(duration_s=60), severity=RULES, replay=ReplayPlan(script=script)
    )
    assert replayed.reason == "replay_reproduced"
    assert replayed.findings[0].fingerprint == found.fingerprint


def test_blank_screen_wait_stays_within_the_component_budget(tmp_path: Path) -> None:
    """Öğe çizmeyen ekran (cihazda Compose'un PreviewActivity'si) 3 sn bekletiyordu: 30 sn yerine 30,9."""
    model = {
        **MODEL,
        "launch_cost_ms": 1600,
        "screens": {**MODEL["screens"], "share": {"window": "com.x.Share", "elements": []}},
        "bugs": [],
    }
    late = 0
    for duration in range(60, 160, 5):  # boş ekranın fazın sonuna denk geldiği süreler de olsun
        (tmp_path / str(duration)).mkdir()
        _, _, orch = run(tmp_path / str(duration), duration=duration, model=model)
        summary = orch._component_summary()
        assert summary is not None
        assert summary["cases_run"] >= 1
        late += summary["elapsed_s"] > summary["budget_s"]
    assert late == 0
