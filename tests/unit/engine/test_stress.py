"""A8: stres motoru — senaryo ağırlıkları, determinizm, T03/T16 benzeri hatalar (fake), süreç ölümü
sırasında kurtarma yapılmaması ve rapordaki gerçekleşen zamanlama özeti."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml
from pydantic import ValidationError

from aegis.core.config import RunConfig, StressSection
from aegis.core.models import Action, ActionType, Capability, ScreenState
from aegis.drivers.fake.app_model import FakeAppModel
from aegis.engine.navigation import find_path
from aegis.engine.screen_graph import ScreenGraph
from aegis.engine.stress import StressEngine
from aegis.reporting.builder import (
    LIMITATION_NO_PROCESS_DEATH,
    LIMITATION_RAPID_FALLBACK,
    _stress_limitations,
)

from .helpers import run_fake

FIXTURE = Path(__file__).parents[2] / "fixtures" / "fake_apps" / "stress.yaml"
ALL = frozenset(Capability)


def model(**changes: Any) -> FakeAppModel:
    data = yaml.safe_load(FIXTURE.read_text(encoding="utf-8"))
    data.update(changes)
    return FakeAppModel.model_validate(data)


def cfg(stress: dict[str, Any] | None = None, duration: int = 120) -> RunConfig:
    return RunConfig.model_validate(
        {
            "run": {
                "duration_s": duration,
                "settle_ms": 100,
                "phases": ["explore", "stress"],
                "phase_ratios": {"explore": 0.25, "fuzz": 0.0, "stress": 0.75, "net_chaos": 0.0},
            },
            "stress": stress or {},
        }
    )


def test_weights_follow_capabilities_and_remainder_goes_to_rapid_tap() -> None:
    engine = StressEngine(StressSection(), 1, ALL)
    assert engine.weights["rapid_tap"] == pytest.approx(0.55)
    assert engine.weights["process_death"] == pytest.approx(0.10)
    limited = StressEngine(StressSection(), 1, ALL - {Capability.PROCESS_KILL, Capability.MEMORY_PRESSURE})
    assert limited.weights["process_death"] == 0
    assert limited.weights["memory_pressure"] == 0
    assert limited.weights["rapid_tap"] == pytest.approx(0.55)  # pay başka senaryoya kaymaz
    assert not StressEngine(StressSection(), 1, frozenset()).enabled
    with pytest.raises(ValidationError):
        StressSection(rotate_probability=0.6, process_death_probability=0.6)
    with pytest.raises(ValidationError):
        StressSection(rotate_after_tap_ms=(500, 100))


def test_every_enabled_scenario_is_tried_once_before_weighted_picks() -> None:
    for seed in range(20):
        engine = StressEngine(StressSection(), seed, ALL)
        first = list(engine._first_pass)
        assert sorted(first) == sorted(engine.weights)  # süreç ölümü (%10) dahil, her biri bir kez
        assert engine._pick() == first[0]
        assert engine._pick() == first[0]  # seçmek listeden çıkarmaz; kurulunca çıkar
    orders = {tuple(StressEngine(StressSection(), seed, ALL)._first_pass) for seed in range(20)}
    assert len(orders) > 1  # sıra tohuma bağlı
    assert (
        StressEngine(StressSection(), 5, ALL)._first_pass == StressEngine(StressSection(), 5, ALL)._first_pass
    )
    limited = StressEngine(StressSection(), 1, ALL - {Capability.PROCESS_KILL})
    assert "process_death" not in limited._first_pass


def test_button_that_sent_a_request_becomes_the_target() -> None:
    """(A13) Adı "kaydet/gönder" gibi olmayan düğme POST gönderdiyse hızlı dokunma ona yapılır; bu ekran
    diğer formlardan önce ama yalnızca bir kez öne geçer."""
    engine = StressEngine(StressSection(), 1, ALL)
    star = _button().model_copy(
        update={"locator": _button().locator.model_copy(update={"resource_id": "com.t:id/star"}), "text": "*"}
    )
    screen = ScreenState(
        screen_hash="s:fav",
        abstraction_level=1,
        foreground_app="com.t",
        window_name=".Fav",
        is_target_app=True,
        elements=(star,),
        captured_at=0.0,
    )
    assert engine._submit(screen) is None
    tap = Action(
        action_id="A1",
        type=ActionType.TAP,
        target=star.locator,
        origin="explorer",
        screen_hash_before="s:fav",
    )
    for change in (
        {"type": ActionType.BACK},
        {"type": ActionType.RAPID_TAP},  # ilk dokunuş ekran değiştirmiş olabilir: istek başka düğmenin
        {"params": {"rapid_fallback": True}},
        {"screen_hash_before": "img:00ff"},
        {"target": None},
    ):
        engine.note_request(tap.model_copy(update=change))
    assert engine.senders == {}
    engine.note_request(tap)
    assert engine._submit(screen) == star
    engine.form_screens["s:aaa"] = True
    assert engine._target_screens("rapid_tap")[0] == "s:fav"
    engine.done_on["process_death", "s:fav"] = 5  # başka senaryo sırayı değiştirmez
    assert engine._target_screens("rapid_tap")[0] == "s:fav"
    engine.done_on["rapid_tap", "s:fav"] = 2
    assert engine._target_screens("rapid_tap")[0] == "s:aaa"


def test_unreachable_target_falls_through_to_the_next_one() -> None:
    """Giriş düğmesi de istek gönderir, ama oturum açıkken giriş ekranına yol yoktur: senaryo bulunulan
    ekrandaki rastgele düğmede harcanmaz, düzenleyiciye gidilir."""
    engine = StressEngine(StressSection(), 1, ALL)
    engine._first_pass = ["rapid_tap"]
    for h in ("login", "editor"):
        tap = Action(
            action_id="A1",
            type=ActionType.TAP,
            target=_button().locator,
            origin="setup_flow",
            screen_hash_before=h,
        )
        engine.note_request(tap)
    engine.done_on["rapid_tap", "editor"] = 1  # giriş ekranı sırada önde
    assert engine._target_screens("rapid_tap") == ["login", "editor"]
    graph = ScreenGraph()
    for source, name, goal in (("home", "menu", "menu"), ("menu", "new", "editor")):
        graph.observe(source)
        graph.observe(goal)
        locator = _button().locator.model_copy(update={"resource_id": f"p:id/{name}"})
        step = Action(
            action_id="A2", type=ActionType.TAP, target=locator, origin="explorer", screen_hash_before=source
        )
        graph.record(source, step, goal)

    def at(h: str) -> ScreenState:
        return ScreenState(
            screen_hash=h,
            abstraction_level=1,
            foreground_app="p",
            is_target_app=True,
            elements=(_button(),),
            captured_at=0.0,
        )

    seen = [engine.next_action(at(h), graph) for h in ("home", "menu", "editor")]
    assert [a.target.resource_id for a in seen if a and a.target] == ["p:id/menu", "p:id/new", "p:id/save"]
    assert seen[2] is not None
    assert seen[2].type is ActionType.RAPID_TAP
    assert engine.nav_failures["editor"] == 0


def test_target_is_reached_from_a_screen_never_seen_before() -> None:
    """Ölçüldü (A13.4, tohum 85): stres, listesi henüz çizilmemiş ana ekranda başladı. Kenarı olmayan bu
    ekrandan yol bulunamayınca düzenleyici elendi ve fazın tamamı arama ekranında geçti (T03, T16 kaçtı)."""

    def at(h: str, *names: str) -> ScreenState:
        buttons = tuple(
            _button().model_copy(
                update={"locator": _button().locator.model_copy(update={"resource_id": f"p:id/{n}"})}
            )
            for n in names
        )
        return ScreenState(
            screen_hash=h,
            abstraction_level=1,
            foreground_app="p",
            window_name=".Main",
            is_target_app=True,
            elements=buttons,
            captured_at=0.0,
        )

    graph = ScreenGraph()
    for h in ("home", "editor", "loading", "empty"):
        graph.observe(h, window_name=".Main", foreground_app="p")
    to_editor = Action(
        action_id="A1",
        type=ActionType.TAP,
        target=at("home", "new").elements[0].locator,
        origin="explorer",
        screen_hash_before="home",
    )
    graph.record("home", to_editor, "editor")
    engine = StressEngine(StressSection(), 1, ALL)
    engine._first_pass = ["rapid_tap"]
    engine.form_screens["editor"] = True

    for _ in range(3):  # düğme görünmüyor: buradan yol yok, ama hedef elenmez
        assert engine._navigate(at("empty", "other"), "editor", graph) is None
    assert engine.nav_failures["editor"] == 0
    step = engine.next_action(at("loading", "new", "other"), graph)
    assert step is not None
    assert step.target is not None
    assert (step.type, step.target.resource_id) == (ActionType.TAP, "p:id/new")

    # Kaydettikten sonra: dolambaçlı yol (başka ekran → geri → düğme) bilinse de görünen düğme seçilir.
    graph.observe("saved", window_name=".Main", foreground_app="p")
    graph.observe("leaky", window_name=".Leaky", foreground_app="p")
    detour = to_editor.model_copy(
        update={"target": at("saved", "leaky").elements[0].locator, "screen_hash_before": "saved"}
    )
    back = Action(action_id="A3", type=ActionType.BACK, origin="explorer", screen_hash_before="leaky")
    graph.record("saved", detour, "leaky")
    graph.record("leaky", back, "home")
    direct = find_path(graph, at("saved", "leaky", "new"), "editor")
    assert direct is not None
    assert [a.target.resource_id for a in direct if a.target] == ["p:id/new"]
    around = find_path(graph, at("saved", "leaky"), "editor")
    assert around is not None
    assert len(around) == 3  # düğme görünmüyorsa bilinen yol
    # Aynı pencerenin yeni hâlinde BACK denenmemiş olsa da bilinen hâllerindeki gibi çalışır.
    graph.observe("leaky2", window_name=".Leaky", foreground_app="p")
    here = at("leaky2", "again").model_copy(update={"window_name": ".Leaky"})
    out = find_path(graph, here, "editor")
    assert out is not None
    assert [a.type for a in out] == [ActionType.BACK, ActionType.TAP]

    arrived = engine.next_action(at("editor", "save"), graph)
    assert arrived is not None
    assert arrived.type is ActionType.RAPID_TAP


def test_arriving_at_the_same_form_with_other_content_counts() -> None:
    """Hedef, arama ekranının eski sonuçlu hâliydi: aynı form açılınca varılmış sayılır, geri dönülmez."""
    field = _button().model_copy(
        update={
            "editable": True,
            "clickable": False,
            "locator": _button().locator.model_copy(update={"resource_id": "p:id/query"}),
        }
    )

    def search(h: str) -> ScreenState:
        return ScreenState(
            screen_hash=h,
            abstraction_level=2,
            foreground_app="p",
            is_target_app=True,
            elements=(field, _button()),
            captured_at=0.0,
        )

    engine = StressEngine(StressSection(), 1, ALL)
    engine._first_pass = ["rapid_tap"]
    engine.observe(search("s2:old"))
    action = engine.next_action(search("s2:new"), ScreenGraph())
    assert action is not None
    assert action.type is ActionType.RAPID_TAP
    assert engine.done_on.total() == 1


def test_path_that_misses_the_goal_is_given_up() -> None:
    engine = StressEngine(StressSection(), 1, ALL)
    engine._first_pass = ["rapid_tap"]
    engine.form_screens["editor"] = True
    graph = ScreenGraph()
    for h in ("home", "editor"):
        graph.observe(h)
    step = Action(
        action_id="A1",
        type=ActionType.TAP,
        target=_button().locator,
        origin="explorer",
        screen_hash_before="home",
    )
    graph.record("home", step, "editor")
    home = ScreenState(
        screen_hash="home",
        abstraction_level=1,
        foreground_app="p",
        is_target_app=True,
        elements=(_button(),),
        captured_at=0.0,
    )
    kinds = [a.type for _ in range(3) if (a := engine.next_action(home, graph))]
    assert kinds[-1] is ActionType.RAPID_TAP  # dokunuş editöre götürmüyor: iki denemeden sonra bırakılır
    assert engine.nav_failures["editor"] == 2


def test_first_pass_scenario_that_cannot_be_built_stays_in_first_pass() -> None:
    engine = StressEngine(StressSection(), 3, ALL)
    engine._first_pass = ["tap_rotate", "background"]
    no_buttons = ScreenState(
        screen_hash="s",
        abstraction_level=1,
        foreground_app="app",
        window_name=".Main",
        is_target_app=True,
        elements=(),
        captured_at=0.0,
    )
    graph: Any = None  # hedef ekran yok → gezinme yok
    assert engine.next_action(no_buttons, graph) is None  # döndürülecek düğme yok
    assert engine._first_pass == ["background", "tap_rotate"]
    action = engine.next_action(no_buttons, graph)
    assert action is not None
    assert action.params["stress"] == "background"
    assert engine._first_pass == ["tap_rotate"]


def test_first_pass_scenario_interrupted_on_the_way_stays_in_first_pass() -> None:
    engine = StressEngine(StressSection(), 3, ALL)
    engine._first_pass = ["tap_rotate", "background"]
    engine.form_screens["editor"] = True  # döndürme hedefi başka ekranda
    here = ScreenState(
        screen_hash="main",
        abstraction_level=1,
        foreground_app="app",
        window_name=".Main",
        is_target_app=True,
        elements=(),
        captured_at=0.0,
    )

    class Graph:
        def path_to(self, target: str, start: str) -> list[Action]:
            return [Action(action_id="", type=ActionType.BACK, origin="explorer")]

        def siblings(self, screen_hash: str) -> list[str]:
            return []

    graph: Any = Graph()
    nav = engine.next_action(here, graph)
    assert nav is not None
    assert nav.type is ActionType.BACK
    engine.abort()  # gezinirken uygulama kapandı → kurtarma
    assert engine._first_pass == ["tap_rotate", "background"]


def test_stress_finds_rotate_during_save_and_process_death_restore(tmp_path: Path) -> None:
    stress = {"rotate_probability": 0.4, "process_death_probability": 0.4, "rapid_back_probability": 0.0}
    result, events, _ = run_fake(tmp_path, model(), seed=3, cfg=cfg(stress))
    crashes = {f.title for f in result.findings if f.rule_id == "STAB-CRASH-001"}
    assert any("IllegalStateException" in t for t in crashes), crashes  # T03 benzeri
    assert any("UninitializedPropertyAccessException" in t for t in crashes), crashes  # T16 benzeri
    finished = next(e for e in events if e.kind == "run_finished").data["stress"]
    assert finished["process_death"]["killed"] >= 1
    assert finished["process_death"]["restore_methods"].get("recents", 0) >= 1
    assert finished["tap_rotate"]["min_ms"] >= 100
    assert finished["tap_rotate"]["max_ms"] <= 500
    assert result.stress == finished
    assert not any(f.rule_id == "STAB-DEATH-001" for f in result.findings)  # aracın kendi öldürmesi


def test_process_death_runs_without_recovery_and_reports_restore(tmp_path: Path) -> None:
    calm = model(bugs=[])
    stress = {"process_death_probability": 1.0, "rotate_probability": 0.0, "background_probability": 0.0,
              "rapid_back_probability": 0.0, "memory_pressure_probability": 0.0}  # fmt: skip
    result, events, _ = run_fake(tmp_path, calm, seed=5, cfg=cfg(stress, duration=60))
    death = result.stress["process_death"] if result.stress else {}
    assert death["runs"] >= 2
    assert death["killed"] == death["runs"]
    assert (
        death["restored"] == death["same_screen"] >= death["runs"] - 1
    )  # sonuncusu bütçe sonunda kesilebilir
    assert death["field_lost"] == 0  # fake kayıtlı durumu (alan dahil) geri yüklüyor
    recoveries = [e for e in events if e.kind == "recovery"]
    assert recoveries == []  # arka plandaki adımlar sırasında "uygulamadan çıkıldı" kurtarması yok
    kinds = [e.data["action"]["type"] for e in events if e.kind == "action_planned"
             and e.data["action"].get("params", {}).get("stress") == "process_death"]  # fmt: skip
    first = kinds.index("background")
    assert kinds[first : first + 3] == ["background", "system", "foreground"]
    assert kinds[first - 1] == "input_text"  # önce forma işaret değeri (canary)


def test_rapid_tap_summary_and_determinism(tmp_path: Path) -> None:
    stress = {"rotate_probability": 0.0, "background_probability": 0.2, "process_death_probability": 0.0,
              "rapid_back_probability": 0.1, "memory_pressure_probability": 0.1}  # fmt: skip
    first, events1, _ = run_fake(tmp_path, model(bugs=[]), seed=9, cfg=cfg(stress), name="a.jsonl")
    second, _, _ = run_fake(tmp_path, model(bugs=[]), seed=9, cfg=cfg(stress), name="b.jsonl")
    assert (tmp_path / "a.jsonl").read_bytes() == (tmp_path / "b.jsonl").read_bytes()
    summary = first.stress or {}
    rapid = summary["rapid_tap"]
    assert rapid["runs"] >= 1
    assert rapid["target_interval_ms"] == [50]
    assert rapid["mean_interval_ms"] == rapid["max_interval_ms"] == 50
    assert summary["scenarios"]["background"] >= 1
    assert set(summary["memory_pressure"]) <= {"RUNNING_CRITICAL", "RUNNING_LOW"}
    assert summary["rapid_back"]["target_interval_ms"] == 100
    planned = [e.data["action"] for e in events1 if e.kind == "action_planned"]
    rapid_taps = [a for a in planned if a["type"] == "rapid_tap"]
    assert rapid_taps
    assert all(a["params"]["submit"] for a in rapid_taps)  # gönderim adayı önce
    assert second.stress == summary


def test_without_rapid_tap_capability_falls_back_to_taps() -> None:
    caps = ALL - {Capability.RAPID_TAP}
    only_rapid = StressSection(
        rotate_probability=0,
        background_probability=0,
        rapid_back_probability=0,
        memory_pressure_probability=0,
        process_death_probability=0,
    )
    engine = StressEngine(only_rapid, 1, caps)
    steps = engine._rapid_tap(_button(), submit=True)
    assert len(steps) == 10
    assert all(s.action.params["rapid_fallback"] for s in steps)
    assert engine.summary()["rapid_tap"]["fallback_runs"] == 1


def test_report_limitations_for_stress() -> None:
    assert _stress_limitations({}) == []
    notes = _stress_limitations({"weights": {"process_death": 0}, "rapid_tap": {"fallback_runs": 2}})
    assert notes == [LIMITATION_RAPID_FALLBACK, LIMITATION_NO_PROCESS_DEATH]
    assert _stress_limitations({"weights": {"process_death": 0.1}}) == []
    slow = {
        "weights": {"process_death": 0.1},
        "rapid_tap": {"target_interval_ms": [30], "mean_interval_ms": 163.6},
    }
    assert len(_stress_limitations(slow)) == 1
    assert "163.6 ms" in _stress_limitations(slow)[0]


def _button() -> Any:
    from aegis.core.models import Bounds, ElementType, Locator, UIElement

    bounds = Bounds(x1=0, y1=0, x2=500, y2=80)
    return UIElement(
        element_id="save",
        element_type=ElementType.BUTTON,
        text="Kaydet",
        bounds=bounds,
        clickable=True,
        locator=Locator(
            resource_id="p:id/save", text="Kaydet", class_name="W", structural_path="save", bounds=bounds
        ),
    )


def test_cli_stress_lines_are_console_safe() -> None:
    from aegis.cli.commands.run import _stress_lines

    lines = _stress_lines(
        {
            "scenarios": {"rapid_tap": 2, "tap_rotate": 1, "process_death": 1},
            "rapid_tap": {
                "intervals": 38,
                "mean_interval_ms": 61.2,
                "p95_interval_ms": 80,
                "max_interval_ms": 95,
                "target_interval_ms": [30],
            },
            "tap_rotate": {"min_ms": 120, "max_ms": 480, "mean_ms": 300.0, "target_ms": [100, 500]},
            "process_death": {"runs": 1, "killed": 1, "restored": 1, "restore_methods": {"recents": 1}},
        }
    )
    assert len(lines) == 4
    assert "maks 95 ms" in lines[1]
    for line in lines:
        line.encode("cp1254")  # Windows konsolu (borulu çıktı) UnicodeEncodeError vermemeli
    assert _stress_lines(None) == []
