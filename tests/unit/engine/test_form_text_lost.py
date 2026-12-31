"""Arka planda öldürülen uygulamada kaybolan form metni (STAB-STATE-001, ADR 0092)."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from aegis.core.config import StressSection, default_config_dir
from aegis.core.models import (
    Action,
    ActionResult,
    ActionType,
    Bounds,
    Capability,
    ElementType,
    Locator,
    ScreenState,
    UIElement,
)
from aegis.core.severity import load_severity_rules
from aegis.engine.screen_graph import ScreenGraph
from aegis.engine.stress import StressEngine
from aegis.oracles.form_state import FormStateOracle

from ..oracles.test_a6_oracles import RecentCtx, ev
from .helpers import run_fake
from .test_a6_scenarios import GATE

MARKER = "AGC-1"


def form(
    text: str, *, name: str | None = "p:id/title", password: bool = False, h: str = "form"
) -> ScreenState:
    bounds = Bounds(x1=0, y1=0, x2=500, y2=80)
    field = UIElement(
        element_id="title",
        element_type=ElementType.INPUT,
        text=text,
        bounds=bounds,
        editable=True,
        password=password,
        locator=Locator(
            resource_id=name, text=text, class_name="EditText", structural_path="0/1", bounds=bounds
        ),
    )
    return ScreenState(
        screen_hash=h,
        abstraction_level=1,
        foreground_app="p",
        window_name=".Edit",
        is_target_app=True,
        elements=(field,),
        captured_at=0.0,
    )


def play(
    back: Callable[[int], ScreenState],
    before: ScreenState | None = None,
    *,
    empty: ScreenState | None = None,
    method: str = "recents",
    rounds: int = 2,
) -> tuple[list[dict[str, Any]], list[ActionType]]:
    """Senaryoyu `rounds` kez oynatır; `back(n)`: dönüşten sonraki n. bakışta (0'dan) görülen ekran."""
    engine = StressEngine(StressSection(), 1, frozenset(Capability), marker=lambda _: MARKER)
    start = empty or form("")
    typed = before or form(MARKER)
    lost, kinds = [], []
    for _ in range(rounds):
        engine._first_pass, engine._want = ["process_death"], None
        engine.observe(start)
        shown, looks = start, 0
        for _ in range(5):
            action = engine.next_action(shown, ScreenGraph())
            assert action is not None
            kinds.append(action.type)
            achieved = {"killed": True, "method": method}
            result = ActionResult(action_id="A", ok=True, achieved=achieved, started_at=0, ended_at=1)
            engine.on_result(action, result)
            if action.type is ActionType.INPUT_TEXT:
                shown = typed
            elif action.type in (ActionType.FOREGROUND, ActionType.WAIT):
                shown = back(looks)
                looks += 1
            engine.observe(shown)
            lost += engine.take_lost_text()
            if looks and engine._restore is None:
                break
    return lost, kinds


@pytest.mark.parametrize("name", ["p:id/title", None])  # Compose alanında çoğu zaman kimlik yok
def test_reported_after_two_losses(name: str | None) -> None:
    typed, empty = form(MARKER, name=name), form("", name=name)
    assert play(lambda _: empty, typed, empty=empty, rounds=1)[0] == []
    lost, kinds = play(lambda _: empty, typed, empty=empty)
    assert lost == [{"window_name": ".Edit", "field": name or "", "attempts": 2, "scenario": "process_death"}]
    assert kinds.count(ActionType.WAIT) == 2  # her kayıpta bir kez daha bakıldı


def test_second_attempt_follows_the_first() -> None:
    engine = StressEngine(StressSection(), 1, frozenset(Capability), marker=lambda _: MARKER)
    engine._process_death(form(""))
    restore = engine._restore
    assert restore is not None
    engine._note_lost_text(form(""), restore)
    assert engine._want == "process_death"
    assert engine.take_lost_text() == []


def test_text_that_comes_back_late_is_not_lost() -> None:
    lost, kinds = play(lambda look: form(MARKER if look else ""))
    assert lost == []
    assert ActionType.WAIT in kinds


@pytest.mark.parametrize(
    "case",
    [
        {"back": lambda _: form(MARKER)},  # metin korundu
        {"back": lambda _: form("", name="p:id/other", h="list")},  # başka ekran: kaydedilmiş olabilir
        {"back": lambda _: form(""), "before": form("")},  # alan metni hiç almadı
        {"back": lambda _: form(""), "method": "launcher"},  # sistem kayıtlı durumu geri vermez
        {
            "back": lambda _: form("", password=True),
            "before": form(MARKER, password=True),
            "empty": form("", password=True),
        },
        {
            "back": lambda _: form("", name="p:id/search"),
            "before": form(MARKER, name="p:id/search"),
            "empty": form("", name="p:id/search"),
        },
    ],
)
def test_not_reported(case: dict[str, Any]) -> None:
    lost, kinds = play(**case)
    assert lost == []
    assert ActionType.WAIT not in kinds


def test_finding() -> None:
    event = ev("technical", name="form_text_lost", window_name=".Edit", field="p:id/title", attempts=2)
    [finding] = FormStateOracle().on_event(RecentCtx([]), event)
    assert finding.rule_id == "STAB-STATE-001"
    assert finding.title == "Arka planda kapatılınca formda yazılan metin kayboluyor (.Edit, title)"
    crash = ev("device_event", event={"type": "crash_managed"})
    assert FormStateOracle().on_event(RecentCtx([crash]), event) == []
    assert FormStateOracle().on_event(RecentCtx([]), ev("technical", name="preflight")) == []


def with_element(screen: ScreenState, element: UIElement) -> ScreenState:
    return screen.model_copy(update={"elements": (element, *screen.elements)})


def button(label: str) -> UIElement:
    bounds = Bounds(x1=0, y1=100, x2=500, y2=180)
    return UIElement(
        element_id=label,
        element_type=ElementType.BUTTON,
        text=label,
        bounds=bounds,
        clickable=True,
        locator=Locator(text=label, class_name="Button", structural_path="0/2", bounds=bounds),
    )


@pytest.mark.parametrize(("label", "judged"), [("SEARCH", False), ("Ara", False), ("Kaydet", True)])
def test_field_of_a_search_dialog_is_not_judged(label: str, judged: bool) -> None:
    engine = StressEngine(StressSection(), 1, frozenset(Capability), marker=lambda _: MARKER)
    engine._process_death(with_element(form("", name=None), button(label)))
    assert engine._restore is not None
    assert (engine._restore.field is not None) is judged


def test_dropdown_is_skipped_for_a_field_the_user_types_in() -> None:
    bounds = Bounds(x1=0, y1=200, x2=500, y2=280)
    where = Locator(
        resource_id="p:id/currency",
        class_name="android.widget.Spinner",
        structural_path="0/0",
        bounds=bounds,
    )
    dropdown = UIElement(
        element_id="currency", element_type=ElementType.INPUT, bounds=bounds, editable=True, locator=where
    )
    engine = StressEngine(StressSection(), 1, frozenset(Capability), marker=lambda _: MARKER)
    typed = engine._process_death(with_element(form(""), dropdown))[0].action
    assert typed.target is not None
    assert typed.target.resource_id == "p:id/title"
    engine._process_death(form("").model_copy(update={"elements": (dropdown,)}))
    assert engine._restore is not None
    assert engine._restore.field is None


def test_loss_reaches_the_report(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Motorun bildirdiği kayıp orkestratörden kurala ulaşır ve bulgu olur."""
    waiting = [{"window_name": ".Edit", "field": "p:id/title", "attempts": 2}]

    def take(self: StressEngine) -> list[dict[str, Any]]:
        found = waiting[:]
        waiting.clear()
        return found

    rules = load_severity_rules(default_config_dir() / "severity_rules.yaml")
    monkeypatch.setattr(StressEngine, "take_lost_text", take)
    result, _, _ = run_fake(tmp_path, GATE, oracles=[FormStateOracle()], severity=rules)
    assert [f.rule_id for f in result.findings] == ["STAB-STATE-001"]


@pytest.mark.parametrize(("crash_at", "reported"), [(0, True), (2, False), (3, False)])
def test_only_a_crash_during_the_tries_explains_the_loss(crash_at: int, reported: bool) -> None:
    """link-clear: denemeden 4 sn önceki ilgisiz çökme gerçek kaybı gizliyordu (koşu 52842395358)."""
    typed = {"type": "input_text", "params": {"stress": "process_death"}}
    recent = [ev("action_planned", action={"type": "input_text", "params": {}})]
    recent += [ev("action_planned", action=typed), ev("action_planned", action=typed)]
    recent.insert(crash_at, ev("device_event", event={"type": "crash_managed"}))
    event = ev("technical", name="form_text_lost", window_name=".Edit", field="", attempts=2)
    assert bool(FormStateOracle().on_event(RecentCtx(recent), event)) is reported


@pytest.mark.parametrize("scenario", ["process_death", "setting_change"])
def test_form_without_a_button_is_a_target(scenario: str) -> None:
    """link-clear: düğmelerin adı yok; senaryo o an açık olan ekranda kalıyor, forma hiç gitmiyordu."""
    home = form("", h="home").model_copy(update={"elements": (), "window_name": ".Home"})
    graph = ScreenGraph()
    for h, window in (("home", ".Home"), ("form", ".Edit")):
        graph.observe(h, window_name=window, foreground_app="p")
    opened = form("").elements[0].locator
    tap = Action(action_id="A", type=ActionType.TAP, target=opened, origin="explorer")
    graph.record("home", tap, "form")

    engine = StressEngine(StressSection(), 1, frozenset(Capability), marker=lambda _: MARKER)
    engine.observe(form("", h="secret", password=True))
    engine.observe(form(""))
    engine.observe(home)
    assert engine._target_screens(scenario) == ["form"]
    assert engine._target_screens("rapid_tap") == []  # basılacak düğmesi yok

    engine._first_pass, engine._want = [], scenario
    step = engine.next_action(home, graph)
    assert step is not None
    assert (step.type, step.params.get("stress")) == (ActionType.TAP, None)  # forma gidiyor
    engine.observe(form(""))
    step = engine.next_action(form(""), graph)
    assert step is not None
    assert (step.type, step.params["stress"]) == (ActionType.INPUT_TEXT, scenario)
