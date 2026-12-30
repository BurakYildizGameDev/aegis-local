"""Arka planda öldürülen uygulamada kaybolan form metni (STAB-STATE-001, ADR 0092)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest

from aegis.core.config import StressSection
from aegis.core.models import (
    ActionResult,
    ActionType,
    Bounds,
    Capability,
    ElementType,
    Locator,
    ScreenState,
    UIElement,
)
from aegis.engine.screen_graph import ScreenGraph
from aegis.engine.stress import StressEngine
from aegis.oracles.form_state import FormStateOracle

from ..oracles.test_a6_oracles import RecentCtx, ev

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
    assert lost == [{"window_name": ".Edit", "field": name or "", "attempts": 2}]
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
