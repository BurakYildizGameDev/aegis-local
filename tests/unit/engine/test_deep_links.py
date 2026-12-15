"""Deep link fuzz'ı (A12.2): adres üretimi, plan, yönlendirme bulgusu, arayüzle birleştirme (ADR 0027)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from aegis.cli.commands.replay import compare
from aegis.core.findings import Severity
from aegis.core.hints import DynamicHints, IntentFilterHint, StaticResult
from aegis.core.models import ActionResult, ActionType, ElementType, ScreenState
from aegis.core.rundir import RunDir
from aegis.core.severity import SeverityRules
from aegis.engine.component_fuzzer import ComponentFuzzer, describe_input
from aegis.engine.link_targets import (
    REDIRECT_HOST,
    expand_redirect,
    link_bases,
)
from aegis.engine.orchestrator import Orchestrator
from aegis.engine.replay import ReplayPlan, load_script
from aegis.oracles.crash import CrashOracle
from aegis.oracles.deep_link import DeepLinkRedirectOracle
from aegis.reporting.builder import build_report
from aegis.reporting.html_report import render_html

from .helpers import config, run_fake
from .test_component_fuzzer import APP, hint, setup

RULES = SeverityRules(
    {"STAB-CRASH-*": Severity.HIGH, "CMP-CRASH-001": Severity.MEDIUM, "DL-REDIR-001": Severity.MEDIUM}
)
LINK = "com.x.Link"
NFE = "java.lang.NumberFormatException"


def view(**kw: Any) -> IntentFilterHint:
    return IntentFilterHint(
        **{
            "actions": ("android.intent.action.VIEW",),
            "categories": ("android.intent.category.BROWSABLE",),
            "schemes": ("notes",),
            **kw,
        }
    )


def test_intent_filter_link_and_launcher_properties_are_not_fields() -> None:
    link = view()
    launcher = IntentFilterHint(categories=("android.intent.category.LAUNCHER",))

    assert link.opens_links
    assert launcher.is_launcher
    assert "opens_links" not in link.model_dump()
    assert "is_launcher" not in launcher.model_dump()


HINTS = DynamicHints(exported_components=(hint(LINK, intent_filters=(view(hosts=("open",)),)),))
MODEL: dict[str, Any] = {
    "app_id": "com.x",
    "start": "main",
    "screens": {
        "main": {"window": "com.x.Main", "elements": [{"id": "a", "goto": "b"}, {"id": "c"}]},
        "b": {"elements": [{"id": "d"}]},
        "note": {"window": LINK, "elements": [{"id": "t", "type": "text", "text": "not"}]},
    },
    "components": {LINK: "note"},
    "deep_links": {"notes://open": "note"},
    "bugs": [
        {"when": {"screen": "note", "link_contains": "/abc"}, "then": "crash_managed", "exception": NFE}
    ],
}


def fuzzer(*filters: IntentFilterHint, **components: Any) -> ComponentFuzzer:
    hints = DynamicHints(exported_components=(hint(LINK, intent_filters=filters),))
    return ComponentFuzzer(setup(**components), hints, APP, 1)


def run(tmp_path: Path, model: dict[str, Any], hints: DynamicHints = HINTS, duration: int = 300) -> Any:
    def wire(orch: Orchestrator) -> None:
        orch.static = lambda: StaticResult(app=APP, hints=hints)
        orch.component_setup = setup()

    return run_fake(
        tmp_path,
        model,
        cfg=config(duration_s=duration),
        severity=RULES,
        oracles=[CrashOracle(), DeepLinkRedirectOracle()],
        on_orchestrator=wire,
    )


# ------------------------------------------------------------ adres üretimi
@pytest.mark.parametrize(
    ("flt", "parent", "valid"),
    [
        (view(hosts=("open",)), "notes://open", "notes://open/1"),
        (view(), "notes://aegis.invalid", "notes://aegis.invalid/1"),
        (view(hosts=("*.x.com",)), "notes://www.x.com", "notes://www.x.com/1"),
        (view(hosts=("h",), paths=("/notes",)), "notes://h/notes", "notes://h/notes"),
        (view(hosts=("h",), paths=("notes/",)), "notes://h/notes", "notes://h/notes/"),
        (view(hosts=("h",), paths=("~/n/.*",)), "notes://h/n", "notes://h/n/1"),
        (view(hosts=("h",), paths=("~/n/[0-9]+/edit",)), "notes://h/n/1", "notes://h/n/1/edit"),
        (view(hosts=("h",), paths=("~/a\\\\.html",)), "notes://h", "notes://h/a.html"),
    ],
)
def test_link_bases(flt: IntentFilterHint, parent: str, valid: str) -> None:
    (base,) = link_bases(flt, 10)
    assert (base.parent, base.valid, base.browsable) == (parent, valid, True)


def test_link_bases_skips_and_limits() -> None:
    assert link_bases(view(actions=("android.intent.action.SENDTO",)), 10) == []
    assert link_bases(view(schemes=("content", "file")), 10) == []
    many = view(schemes=("a", "b"), hosts=("x", "y"), paths=("/1", "/2"), categories=())
    assert len(link_bases(many, 10)) == 8
    assert len(link_bases(many, 3)) == 3
    assert not link_bases(many, 3)[0].browsable


def test_expand_redirect_is_reserved_and_encoded() -> None:
    query, host = expand_redirect("a={redirect}&b={redirect}")
    assert host == REDIRECT_HOST
    assert REDIRECT_HOST.endswith(".invalid")  # RFC 2606: hiçbir zaman çözülmez
    assert query.count("https%3A%2F%2Faegis-redirect.invalid%2Faegis") == 2
    assert expand_redirect("q=1") == ("q=1", None)


# ------------------------------------------------------------ plan
def test_basic_cases_come_first_and_filter_is_not_started_by_name() -> None:
    cases = fuzzer(view(hosts=("open",))).cases
    assert [c.label for c in cases[:4]] == [
        "link:valid",
        "link:segment.word",
        "link:query.redirect",
        "empty",  # adresle zaten açıldı: boş başlatma temel vakaların sonunda
    ]
    assert [c.uri for c in cases[:2]] == ["notes://open/1", "notes://open/abc"]
    assert cases[2].redirect_host == REDIRECT_HOST
    action = cases[0].to_action(5)
    assert (action.type, action.payload, action.origin) == (
        ActionType.OPEN_DEEP_LINK,
        "notes://open/1",
        "static",
    )
    assert action.params["categories"] == ["android.intent.category.BROWSABLE"]
    long = next(c for c in cases if c.label == "link:segment.long").to_action(0)
    assert long.payload == "notes://open/"
    assert describe_input(long) == "`notes://open/` + 10000 karakter dolgu"
    assert len(long.model_dump_json()) < 500  # günlükte kısa


def test_only_first_base_is_basic() -> None:
    cases = fuzzer(view(hosts=("a", "b"))).cases
    second = [i for i, c in enumerate(cases) if c.uri and "//b" in c.uri]
    assert second
    assert min(second) >= 4


def test_deep_links_and_activities_are_separate_switches() -> None:
    only_links = fuzzer(view(), include=["receiver"])
    assert only_links.cases
    assert all(c.uri for c in only_links.cases)
    only_components = fuzzer(view(), deep_links=False)
    assert not [c for c in only_components.cases if c.uri]
    neither = fuzzer(view(), deep_links=False, include=["receiver"])
    assert neither.cases == ()
    assert neither.skipped == {"disabled": 1}


def _outcome(f: ComponentFuzzer, label: str, code: str) -> None:
    case = next(c for c in f.cases if c.label == label)
    result = ActionResult(action_id="", ok=False, error_code=code, started_at=0, ended_at=0)
    f.on_result(case.to_action(0), result)


def _remaining(f: ComponentFuzzer) -> set[str]:
    out = set()
    while (case := f.next_case()) is not None:
        out.add(case.label)
    return out


def test_unresolved_segment_drops_only_segments() -> None:
    f = fuzzer(view(hosts=("h",), paths=("/exact",)))
    _outcome(f, "link:segment.word", "DEEP_LINK_UNRESOLVED")
    left = _remaining(f)
    assert not [x for x in left if x.startswith("link:segment")]
    assert {"link:valid", "link:query.redirect", "empty"} <= left


def test_unresolved_valid_drops_whole_base_and_crashes_drop_their_group() -> None:
    f = fuzzer(view())
    _outcome(f, "link:valid", "DEEP_LINK_UNRESOLVED")
    assert not [x for x in _remaining(f) if x.startswith("link:")]
    f = fuzzer(view(), max_same_crash=1)
    f.on_crash(LINK, "link:notes://aegis.invalid/1:segment", "NFE")
    left = _remaining(f)
    assert not [x for x in left if x.startswith("link:segment")]
    assert "link:query.redirect" in left
    assert "empty" in left


# ------------------------------------------------------------ orkestratör
def test_deep_link_crash(tmp_path: Path) -> None:
    result, _, orch = run(tmp_path, MODEL)
    (found,) = result.findings
    assert found.rule_id == "CMP-CRASH-001"
    assert found.title == f"Deep link uygulamayı çökertti: Link ({NFE})"
    assert "`notes://open/abc`" in found.description
    assert "web sayfası" in found.description
    assert found.origins == ("deep_link",)
    assert found.repro is not None
    assert len(found.repro.action_ids) == 1
    assert not [sig for _, sig in orch.graph.edges if "deep_link" in sig]

    script = load_script(tmp_path, found.finding_id)
    assert [s.action.type for s in script.steps] == [ActionType.OPEN_DEEP_LINK]
    (tmp_path / "r").mkdir()
    replayed, _, _ = run_fake(
        tmp_path / "r", MODEL, cfg=config(duration_s=60), severity=RULES, replay=ReplayPlan(script=script)
    )
    assert replayed.reason == "replay_reproduced"
    assert replayed.findings[0].fingerprint == found.fingerprint


def test_open_redirect_to_external_app(tmp_path: Path) -> None:
    model = {**MODEL, "bugs": [], "open_redirect": "next"}
    result, _, _ = run(tmp_path, model)
    (found,) = result.findings
    assert found.rule_id == "DL-REDIR-001"
    assert found.cwe == "CWE-601"
    assert "dış uygulamada" in found.title
    assert REDIRECT_HOST in found.description
    assert found.repro is not None
    assert len(found.repro.action_ids) == 1
    (tmp_path / "r").mkdir()
    replayed, _, _ = run_fake(
        tmp_path / "r",
        model,
        cfg=config(duration_s=60),
        severity=RULES,
        oracles=[DeepLinkRedirectOracle()],
        replay=ReplayPlan(script=load_script(tmp_path, found.finding_id)),
    )
    assert replayed.reason == "replay_reproduced"


def test_open_redirect_in_webview(tmp_path: Path) -> None:
    """WebView hata sayfası: adres + `net::ERR_…` metni aynı ekranda. Biri eksikse bulgu yok."""
    page = [
        {
            "id": "m",
            "type": "text",
            "text": f"The webpage at https://{REDIRECT_HOST}/aegis could not be loaded",
        },
        {"id": "e", "type": "text", "text": "net::ERR_NAME_NOT_RESOLVED"},
    ]
    for count, name in ((2, "both"), (1, "only_host")):
        screens = {**MODEL["screens"], "note": {"window": LINK, "elements": page[:count]}}
        root = tmp_path / name
        root.mkdir()
        result, _, _ = run(root, {**MODEL, "bugs": [], "screens": screens})
        rules = [(f.rule_id, f.masvs) for f in result.findings]
        assert rules == ([("DL-REDIR-001", "MASVS-PLATFORM-2")] if count == 2 else [])
    # Bulgu son adımın EKRANINDAN anlaşılıyor: replay son adımdan sonra da ekrana bakmalı.
    both = tmp_path / "both"
    (both / "r").mkdir()
    replayed, _, _ = run_fake(
        both / "r",
        {**MODEL, "bugs": [], "screens": {**MODEL["screens"], "note": {"window": LINK, "elements": page}}},
        cfg=config(duration_s=60),
        severity=RULES,
        oracles=[DeepLinkRedirectOracle()],
        replay=ReplayPlan(script=load_script(both, "F-0001")),
    )
    assert replayed.reason == "replay_reproduced"


def test_browser_showing_the_given_address_is_not_a_redirect(tmp_path: Path) -> None:
    """A17 körlemesine tur: tarayıcı verilen adresi açar; hata sayfası o adresi yazar ve yönlendirme host'u
    yalnızca kodlanmış sorgu parametresinin içinde geçer. Bu yönlendirme değildir."""
    page = [
        {
            "id": "m",
            "type": "text",
            "text": "The webpage at http://aegis.invalid/1?redirect=https%3A%2F%2F"
            f"{REDIRECT_HOST}%2Faegis could not be loaded because:",
        },
        {"id": "e", "type": "text", "text": "net::ERR_NAME_NOT_RESOLVED"},
    ]
    screens = {**MODEL["screens"], "note": {"window": LINK, "elements": page}}
    result, _, _ = run(tmp_path, {**MODEL, "bugs": [], "screens": screens})
    assert [f.rule_id for f in result.findings] == []


@pytest.mark.parametrize(("load_s", "found"), [(2.5, True), (60.0, False)])
def test_slow_web_view_is_observed_again(tmp_path: Path, load_s: float, found: bool) -> None:
    """Web görünümü ekranda ama sayfası henüz çizilmemiş (cihazda seed 61): vaka hemen kapatılmaz."""
    page = [
        {"id": "w", "type": "button", "text": ""},
        {"id": "m", "type": "text", "text": f"The webpage at https://{REDIRECT_HOST}/aegis"},
        {"id": "e", "type": "text", "text": "net::ERR_NAME_NOT_RESOLVED"},
    ]
    model = {**MODEL, "bugs": [], "screens": {**MODEL["screens"], "note": {"window": LINK, "elements": page}}}

    def wire(orch: Orchestrator) -> None:
        orch.static = lambda: StaticResult(app=APP, hints=HINTS)
        orch.component_setup = setup()
        original = orch.driver.get_screen
        opened: list[float] = []

        def slow() -> ScreenState:
            screen = original()
            if screen.window_name != LINK:
                opened.clear()
                return screen
            opened.append(orch.ctx.clock.now())
            web = screen.elements[0].model_copy(update={"element_type": ElementType.WEBVIEW})
            rest = screen.elements[1:] if opened[-1] - opened[0] >= load_s else ()
            return screen.model_copy(update={"elements": (web, *rest)})

        orch.driver.get_screen = slow  # type: ignore[method-assign]

    result, events, _ = run_fake(
        tmp_path,
        model,
        cfg=config(duration_s=300),
        severity=RULES,
        oracles=[DeepLinkRedirectOracle()],
        on_orchestrator=wire,
    )
    assert [f.rule_id for f in result.findings] == (["DL-REDIR-001"] if found else [])
    (case,) = [
        e.ts for e in events if e.kind == "action_planned" and e.data["action"]["params"].get("redirect_host")
    ]
    following = next(e.ts for e in events if e.kind == "action_planned" and e.ts > case)
    assert following - case < 8  # bekleme sınırlıdır


def test_unrelated_external_address_is_not_a_redirect(tmp_path: Path) -> None:
    result, events, _ = run(tmp_path, {**MODEL, "bugs": [], "open_redirect": "other"})
    assert result.findings == ()
    opened = [e.data["event"] for e in events if e.kind == "device_event"]
    assert not [e for e in opened if e["metadata"].get("source") == "activity_start"]


# ------------------------------------------------------------ birleştirme
MERGE_MODEL: dict[str, Any] = {
    **MODEL,
    "screens": {
        "main": {"window": "com.x.Main", "elements": [{"id": "a", "goto": "note"}]},
        "note": {"window": LINK, "elements": [{"id": "t"}]},
    },
    # Ekran her açıldığında (deep link ya da arayüz) aynı yerde çöker.
    "bugs": [{"when": {"screen": "note", "visit_count_gt": 0}, "then": "crash_managed", "exception": NFE}],
}


def test_same_crash_from_link_and_ui_is_one_finding(tmp_path: Path) -> None:
    result, events, _ = run(tmp_path, MERGE_MODEL)
    crashes = [f for f in result.findings if "CRASH" in f.rule_id]
    assert len(crashes) == 1
    found = crashes[0]
    assert found.rule_id == "CMP-CRASH-001"
    assert set(found.origins) == {"component", "deep_link", "ui"}
    assert [m.rule_id for m in found.merged] == ["STAB-CRASH-001"]
    assert found.severity is Severity.HIGH  # arayüzden de ulaşılıyor: yüksek olan şiddet
    assert found.occurrences > 2

    report = build_report(RunDir(tmp_path))  # rapor yalnızca olaylardan kurulur (K4)
    (built,) = [f for f in report.findings if "CRASH" in f.rule_id]
    assert (built.origins, built.merged, built.severity) == (found.origins, found.merged, found.severity)
    html = render_html(report, RunDir(tmp_path))
    assert "Görüldüğü yol: deep link, dışa açık bileşen, arayüz" in html  # bulunma sırasıyla
    assert "+STAB-CRASH-001" in html
    raw = [e.data for e in events if e.kind == "finding" and "merged" in e.data]
    assert len(raw) == 1  # değişiklik yalnızca bir kez yazılır
    json.dumps(raw)


def test_diff_matches_merged_finding_with_ui_only_run(tmp_path: Path) -> None:
    """Bir koşu çökmeyi yalnızca arayüzden, diğeri hem deep link'ten hem arayüzden gördü: aynı bulgu."""
    (tmp_path / "ui").mkdir()
    (tmp_path / "both").mkdir()
    run_fake(tmp_path / "ui", MERGE_MODEL, cfg=config(duration_s=60), severity=RULES)
    run(tmp_path / "both", MERGE_MODEL)
    ui, both = (build_report(RunDir(tmp_path / n)) for n in ("ui", "both"))
    assert {f.rule_id for f in ui.findings} == {"STAB-CRASH-001"}
    for a, b in ((ui, both), (both, ui)):
        result = compare(a, b)
        assert (result["new"], result["closed"], len(result["persisting"])) == ([], [], 1)
