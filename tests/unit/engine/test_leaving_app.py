"""Uygulamadan çıkışların maliyeti: kurtarma, stres hedefi ve gezinme yolu (ADR 0021 eki)."""

from __future__ import annotations

from typing import Any

import pytest

from aegis.core.config import StressSection
from aegis.core.models import (
    Action,
    ActionResult,
    ActionType,
    Bounds,
    Capability,
    ElementType,
    Locator,
    ResetLevel,
    ScreenState,
    UIElement,
)
from aegis.engine.navigation import find_path
from aegis.engine.recovery import Problem, RecoveryLadder
from aegis.engine.screen_graph import ScreenGraph, action_signature
from aegis.engine.stress import StressEngine

LAUNCHER = "com.launcher"
PICKER = "com.picker"


def button(name: str, text: str = "Kaydet") -> UIElement:
    bounds = Bounds(x1=0, y1=0, x2=500, y2=80)
    return UIElement(
        element_id=name,
        element_type=ElementType.BUTTON,
        text=text,
        bounds=bounds,
        clickable=True,
        locator=Locator(resource_id=name, text=text, class_name="W", structural_path=name, bounds=bounds),
    )


def screen(h: str, *elements: UIElement, app: str = "p", window: str = ".Main") -> ScreenState:
    return ScreenState(
        screen_hash=h,
        abstraction_level=1,
        foreground_app=app,
        window_name=window,
        is_target_app=app == "p",
        elements=elements,
        captured_at=0.0,
    )


# ---------------------------------------------------------------- kurtarma
class Host:
    """`back_works`: BACK hedefe döndürür mü; `front_works`: FOREGROUND döndürür mü."""

    def __init__(self, back_works: bool, front_works: bool = True) -> None:
        self.back_works = back_works
        self.front_works = front_works
        self.home = False
        self.acts: list[str] = []
        self.events: list[str] = []

    def capabilities(self) -> frozenset[Capability]:
        return frozenset({Capability.BACK, Capability.BACKGROUND_FOREGROUND})

    def rec_screen(self) -> ScreenState:
        return screen("a") if self.home else screen("x", app=LAUNCHER)

    def rec_act(self, action_type: ActionType) -> ActionResult:
        self.acts.append(action_type.value)
        works = self.back_works if action_type is ActionType.BACK else self.front_works
        self.home = self.home or works
        return ActionResult(action_id="", ok=True, started_at=0.0, ended_at=0.0)

    def rec_launch(self) -> list[str]:
        return []

    def rec_reset(self, level: ResetLevel) -> list[str]:
        self.home = True
        return []

    def rec_reconnect(self) -> bool:
        return True

    def rec_alive(self) -> bool:
        return True

    def rec_event(self, reason: str, step: str, **data: Any) -> None:
        self.events.append(step)

    def leave(self, ladder: RecoveryLadder, app: str) -> list[str]:
        self.home, self.acts = False, []
        assert ladder.recover(Problem.LEFT_APP, foreground_app=app).ok
        return self.acts


def test_back_is_skipped_only_where_it_was_useless() -> None:
    host = Host(back_works=False)
    ladder = RecoveryLadder(host)
    assert host.leave(ladder, LAUNCHER) == ["back", "back", "foreground"]
    assert host.leave(ladder, LAUNCHER) == ["foreground"]
    assert host.leave(ladder, PICKER) == ["back", "back", "foreground"]  # başka uygulama ayrıca öğrenilir
    assert host.events == ["foreground"] * 3

    host = Host(back_works=True)
    ladder = RecoveryLadder(host)
    for _ in range(3):
        assert host.leave(ladder, PICKER) == ["back"]


def test_back_is_tried_again_when_the_shortcut_fails() -> None:
    host = Host(back_works=False)
    ladder = RecoveryLadder(host)
    host.leave(ladder, PICKER)
    host.back_works, host.front_works = True, False
    assert host.leave(ladder, PICKER) == ["foreground", "back"]
    assert host.leave(ladder, PICKER) == ["back"]  # öğrenilen bilgi silindi


# ---------------------------------------------------------------- stres hedefi
def engine() -> StressEngine:
    return StressEngine(StressSection(), 1, frozenset(Capability))


def stressed(kind: str, name: str, h: str = "a") -> Action:
    return Action(
        action_id="A1",
        type=ActionType.TAP,
        target=button(name).locator,
        params={"stress": kind},
        origin="stress",
        screen_hash_before=h,
    )


def test_button_that_keeps_leaving_the_app_is_no_longer_a_target() -> None:
    stress = engine()
    first, second = screen("a", button("save")), screen("b", button("save"))
    stress.observe(first)
    stress.observe(second)
    assert set(stress.form_screens) == {"a", "b"}
    stress.note_left(stressed("rapid_tap", "save"))
    assert stress._submit(first) is not None  # bir kez çıkması yetmez
    stress.note_left(stressed("tap_rotate", "save", "b"))  # aynı pencerenin başka hâli de sayılır
    for state in (first, second):
        assert stress._submit(state) is None
        assert stress._any_button(state) is None
        stress.observe(state)
    assert not stress.form_screens

    other = screen("c", button("save"), button("send", "Gönder"), window=".Other")
    stress.observe(other)
    chosen = stress._submit(other)
    assert chosen is not None  # başka penceredeki aynı adlı düğme etkilenmez
    assert chosen.element_id == "save"


@pytest.mark.parametrize("params", [{}, {"stress": "rapid_back"}, {"stress": "background"}])
def test_other_actions_are_not_blamed_for_leaving(params: dict[str, str]) -> None:
    stress = engine()
    here = screen("a", button("save"))
    stress.observe(here)
    for _ in range(3):
        stress.note_left(stressed("", "save").model_copy(update={"params": params}))
    assert stress._submit(here) is not None


# ---------------------------------------------------------------- gezinme
def test_borrowed_back_that_leaves_the_app_is_not_a_path() -> None:
    """Fossify Notes: arama açıkken BACK ana hâle döner, ana hâlin kendisinde uygulamayı kapatır."""
    graph = ScreenGraph()
    for h in ("plain", "search", "goal"):
        graph.observe(h, window_name=".Main", foreground_app="p")
    graph.observe("home", foreground_app=LAUNCHER, is_target_app=False)
    back = Action(action_id="A1", type=ActionType.BACK, origin="explorer")
    graph.record("search", back, "goal")
    borrowed = find_path(graph, screen("plain"), "goal")
    assert borrowed is not None
    assert [a.type for a in borrowed] == [ActionType.BACK]
    graph.record("plain", back, "home")
    assert find_path(graph, screen("plain"), "goal") is None
    assert find_path(graph, screen("search"), "goal") is not None


def test_exit_caused_by_a_crash_does_not_close_the_path() -> None:
    """X14, tohum 3: "Kaydet"in geciken çökmesi "Ayarlar"a basılırken geldi, Ayarlar'a bir daha gidilemedi."""
    graph = ScreenGraph()
    for h in ("empty", "listed", "editor", "settings"):
        graph.observe(h, window_name=".Main" if h in ("empty", "listed") else h, foreground_app="p")
    graph.observe("home", foreground_app=LAUNCHER, is_target_app=False)

    def tap(name: str) -> Action:
        return Action(action_id="A", type=ActionType.TAP, target=button(name).locator, origin="explorer")

    back = Action(action_id="A", type=ActionType.BACK, origin="explorer")
    graph.record("empty", tap("open_settings"), "settings")
    graph.record("listed", tap("note"), "editor")
    graph.record("editor", back, "empty")
    graph.record("listed", tap("open_settings"), "home")
    here = screen("listed", button("open_settings"), button("note"))

    def first() -> str | None:
        path = find_path(graph, here, "settings")
        assert path
        assert path[0].target is not None
        return path[0].target.resource_id

    assert first() == "note"  # kendiliğinden çıkaran düğme kullanılmaz
    graph.mark_faulty("listed", action_signature(tap("open_settings")))
    assert first() == "open_settings"


class StuckHost(Host):
    """BACK ekranın kimliğini değiştirmez; `other_page` ise aynı kimlikle başka bir sayfa açar."""

    def __init__(self, other_page: bool) -> None:
        super().__init__(back_works=True)
        self.other_page = other_page
        self.home = True
        self.told: list[dict[str, Any]] = []

    def rec_screen(self) -> ScreenState:
        shown = "Takvim" if self.other_page and self.acts else "Kayıt"
        bounds = Bounds(x1=0, y1=0, x2=9, y2=9)
        label = UIElement(
            element_id="t",
            element_type=ElementType.TEXT,
            text=shown,
            bounds=bounds,
            locator=Locator(class_name="TextView", structural_path="0", bounds=bounds),
        )
        return screen("a").model_copy(update={"elements": (label,)})

    def rec_event(self, reason: str, step: str, **data: Any) -> None:
        super().rec_event(reason, step)
        self.told.append(data)


def test_back_that_opens_another_page_with_the_same_identity_is_effective() -> None:
    """Ölçüldü (Sunrise Signal): BACK takvimi açtı, kimlik aynı kaldı; "geri dönülemiyor" dendi."""
    moved, stuck = StuckHost(other_page=True), StuckHost(other_page=False)
    assert RecoveryLadder(moved).recover(Problem.STUCK).ok
    assert (moved.events, moved.told[0]["back_effective"]) == (["back"], True)
    assert RecoveryLadder(stuck).recover(Problem.STUCK).ok
    assert (stuck.events, stuck.told[0]["back_effective"]) == (["back", "restart"], False)
