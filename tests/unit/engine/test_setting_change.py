"""Sistem ayarını değiştirip geri alan stres senaryosu (ADR 0093)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from aegis.core.config import StressSection, default_config_dir
from aegis.core.models import Action, ActionResult, ActionType, Capability, ScreenState
from aegis.core.severity import load_severity_rules
from aegis.drivers.fake.driver import FakeDriver
from aegis.engine.screen_graph import ScreenGraph
from aegis.engine.stress import StressEngine
from aegis.oracles.form_state import FormStateOracle

from ..oracles.test_a6_oracles import RecentCtx, ev
from .helpers import run_fake
from .test_form_text_lost import MARKER, form
from .test_stress import cfg, model

ONLY = {
    "process_death_probability": 0.0,
    "rotate_probability": 0.0,
    "background_probability": 0.0,
    "rapid_back_probability": 0.0,
    "memory_pressure_probability": 0.0,
    "resize_probability": 0.0,
    "dpi_change_probability": 0.0,
    "theme_change_probability": 0.0,
    "second_instance_probability": 0.0,
    "paste_probability": 0.0,
    "setting_change_probability": 1.0,
}


def engine() -> StressEngine:
    made = StressEngine(StressSection.model_validate(ONLY), 1, frozenset(Capability), marker=lambda _: MARKER)
    made._first_pass = ["setting_change"]
    return made


def step(stress: StressEngine, shown: ScreenState, ok: bool = True) -> Action:
    action = stress.next_action(shown, ScreenGraph())
    assert action is not None
    stress.on_result(action, ActionResult(action_id="A", ok=ok, achieved={}, started_at=0, ended_at=1))
    return action


def command(action: Action) -> tuple[Any, Any]:
    return action.params.get("setting"), action.params.get("restore")


def once(stress: StressEngine, after: ScreenState) -> tuple[Any, list[dict[str, Any]]]:
    """Senaryoyu bir kez oynatır; ayar geri gelince `after` görülür."""
    stress.observe(form(""))
    assert step(stress, form("")).type is ActionType.INPUT_TEXT
    stress.observe(form(MARKER))
    changed = command(step(stress, form(MARKER)))
    stress.observe(form(""))
    assert step(stress, form("")).type is ActionType.WAIT
    assert stress.take_lost_text() == []  # ayar değişikken karar verilmez
    assert command(step(stress, form(""))) == (changed[0], True)
    stress.observe(after)
    if stress.queue:
        assert step(stress, after).type is ActionType.WAIT
        stress.observe(after)
    return changed, stress.take_lost_text()


def test_lost_text_is_reported_after_two_tries_with_the_same_setting() -> None:
    stress = engine()
    first, lost = once(stress, form(""))
    assert lost == []
    second, lost = once(stress, form(""))
    assert second == first
    assert lost == [
        {"window_name": ".Edit", "field": "p:id/title", "attempts": 2, "scenario": "setting_change"}
    ]


def test_settings_take_turns_when_the_text_is_kept() -> None:
    stress = engine()
    first, lost = once(stress, form(MARKER))
    second, lost_again = once(stress, form(MARKER))
    assert {first[0], second[0]} == {"theme", "font_size"}
    assert lost == lost_again == []


@pytest.mark.parametrize("ok", [True, False])
def test_setting_is_undone_when_the_scenario_is_cut(ok: bool) -> None:
    stress = engine()
    stress.observe(form(""))
    step(stress, form(""))
    changed = command(step(stress, form(MARKER), ok))
    if ok:
        stress.abort()  # çökme: kurtarma senaryoyu bıraktı
    undo = stress.next_action(form(""), ScreenGraph())
    assert undo is not None
    assert command(undo) == (changed[0], True)
    assert stress.undo_setting() is None  # bir kez denenir


def test_not_chosen_without_the_capability() -> None:
    caps = frozenset(Capability) - {Capability.SETTING_CHANGE}
    assert StressEngine(StressSection(), 1, caps).weights["setting_change"] == 0


def test_both_scenarios_share_one_finding() -> None:
    base = {"name": "form_text_lost", "window_name": ".Edit", "field": "p:id/title", "attempts": 2}
    found = [
        FormStateOracle().on_event(RecentCtx([]), ev("technical", **base, scenario=s))[0]
        for s in ("process_death", "setting_change")
    ]
    assert found[0].fingerprint_key == found[1].fingerprint_key
    assert found[1].title.startswith("Tema ya da yazı boyutu değişince")


@pytest.mark.parametrize("loses", [True, False])
def test_end_to_end(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, loses: bool) -> None:
    empty = False
    real_screen, real_perform = FakeDriver.get_screen, FakeDriver.perform
    settings: list[tuple[Any, Any]] = []

    def get_screen(self: FakeDriver) -> ScreenState:
        shown = real_screen(self)
        if not empty:
            return shown
        fields = tuple(e.model_copy(update={"text": ""}) if e.editable else e for e in shown.elements)
        return shown.model_copy(update={"elements": fields})

    def perform(self: FakeDriver, action: Action) -> ActionResult:
        nonlocal empty
        if action.params.get("command") == "change_setting":
            settings.append(command(action))
            empty = loses
        elif action.type is ActionType.INPUT_TEXT:
            empty = False
        return real_perform(self, action)

    monkeypatch.setattr(FakeDriver, "get_screen", get_screen)
    monkeypatch.setattr(FakeDriver, "perform", perform)
    rules = load_severity_rules(default_config_dir() / "severity_rules.yaml")
    result, _, _ = run_fake(
        tmp_path, model(bugs=[]), cfg=cfg(ONLY), oracles=[FormStateOracle()], severity=rules
    )
    assert {f.rule_id for f in result.findings} == ({"STAB-STATE-001"} if loses else set())
    assert result.stress is not None
    assert set(result.stress["setting_change"]) == {"theme", "font_size"}
    # Her değişikliği aynı ayarın geri alınması izler; koşu tam arada bittiyse sonuncuyu teardown geri alır.
    assert len(settings) >= 4
    for (setting, restore), (following, undone) in zip(settings[::2], settings[1::2], strict=False):
        assert (restore, following, undone) == (False, setting, True)
