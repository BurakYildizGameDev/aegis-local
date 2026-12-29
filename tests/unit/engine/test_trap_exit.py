"""Sayfaları aynı ekran kimliğini taşıyan, BACK'i yok sayan sihirbazdan çıkış (ADR 0039 eki)."""

from __future__ import annotations

import random
from collections import Counter
from pathlib import Path
from typing import Any

import pytest

from aegis.core.clock import FakeClock
from aegis.core.models import (
    Action,
    ActionType,
    Bounds,
    Capability,
    ElementType,
    Locator,
    ScreenState,
    UIElement,
)
from aegis.drivers.fake.app_model import FakeAppModel
from aegis.drivers.fake.driver import FakeDriver
from aegis.engine.screen_graph import ScreenGraph, action_signature
from aegis.engine.strategies.candidates import ActionPolicy, trap_exit
from aegis.engine.strategies.unvisited_first import UnvisitedFirst

from .helpers import config, run_fake

CAPS = frozenset({Capability.BACK, Capability.ROTATE})
PAGES = 12


def wizard(back_blocked: bool = True) -> dict[str, Any]:
    screens: dict[str, Any] = {}
    for i in range(PAGES):
        last = i == PAGES - 1
        screens[f"p{i}"] = {
            "window": "Intro",
            "back_blocked": back_blocked,
            "elements": [
                {"id": "title", "text": f"Sayfa {i}"},
                {"id": "description", "text": f"Metin {i}"},
                {"id": "done", "text": "Bitti", "goto": "main"}
                if last
                else {"id": "next", "text": "İleri", "goto": f"p{i + 1}"},
            ],
        }
    screens["main"] = {"window": "Main", "elements": [{"id": "liste", "text": "Liste"}]}
    return {"app_id": "com.fake.wizard", "start": "p0", "screens": screens}


def explore_config(limit: int) -> Any:
    base = config(duration_s=60)
    explore = base.explore.model_copy(update={"max_actions_per_screen": limit, "abstraction_level": 1})
    return base.model_copy(update={"explore": explore})


@pytest.mark.parametrize("seed", [1, 2, 3, 4, 5])
def test_wizard_that_ignores_back_is_completed(tmp_path: Path, seed: int) -> None:
    model = FakeAppModel.model_validate(wizard())
    _, events, _ = run_fake(
        tmp_path, model, seed=seed, cfg=explore_config(12), strategy=UnvisitedFirst(frozenset(Capability))
    )
    windows = [e.data["window_name"] for e in events if e.kind == "screen_observed"]
    assert "Main" in windows


def locate(name: str, index: int) -> Locator:
    return Locator(
        resource_id=name,
        class_name="Button",
        structural_path=f"0/{index}",
        bounds=Bounds(x1=0, y1=index * 10, x2=10, y2=index * 10 + 10),
    )


def screen(*ids: str) -> ScreenState:
    return ScreenState(
        screen_hash="s1:a",
        abstraction_level=1,
        foreground_app="com.fake",
        window_name="Intro",
        is_target_app=True,
        elements=tuple(
            UIElement(
                element_id=i,
                element_type=ElementType.BUTTON,
                locator=locate(i, n),
                bounds=locate(i, n).bounds,
                clickable=True,
            )
            for n, i in enumerate(ids)
        ),
        captured_at=0.0,
    )


def tap(name: str, index: int) -> Action:
    return Action(action_id="", type=ActionType.TAP, target=locate(name, index), origin="explorer")


BACK = Action(action_id="", type=ActionType.BACK, origin="explorer")


def pick(graph: ScreenGraph, *ids: str, seed: int = 1) -> Action | None:
    return trap_exit(screen(*ids), graph, CAPS, ActionPolicy(), random.Random(seed))


def test_back_is_still_used_when_it_may_leave_the_screen() -> None:
    graph = ScreenGraph()
    assert pick(graph, "next") is None  # henüz denenmedi
    graph.record("s1:a", BACK, "s1:a")
    assert pick(graph, "next") is None  # tek gözlem yetmez
    graph.record("s1:a", BACK, "s1:b")
    graph.record("s1:a", BACK, "s1:a")
    assert pick(graph, "next") is None  # bir kez çıkardı


def test_untried_then_advancing_candidate_is_preferred() -> None:
    graph = ScreenGraph()
    for _ in range(2):
        graph.record("s1:a", BACK, "s1:a")
    for _ in range(5):
        for n, name in enumerate(("title", "next")):
            graph.record("s1:a", tap(name, n), "s1:a")
        graph.mark_changed("s1:a", tap("next", 1))

    chosen = pick(graph, "title", "next", "done")
    assert chosen is not None
    assert chosen.target is not None
    assert chosen.target.resource_id == "done"

    picks = Counter(
        a.target.resource_id
        for seed in range(200)
        if (a := pick(graph, "title", "next", seed=seed)) is not None and a.target is not None
    )
    assert picks["next"] > 150


def test_faulty_and_dangerous_candidates_are_left_out() -> None:
    graph = ScreenGraph()
    for _ in range(2):
        graph.record("s1:a", BACK, "s1:a")

    graph.mark_faulty("s1:a", action_signature(tap("next", 0)))
    policy = ActionPolicy(dangerous=["logout"])
    assert trap_exit(screen("next", "logout"), graph, frozenset(), policy, random.Random(1)) is None


def test_back_that_closes_the_app_is_not_repeated() -> None:
    graph = ScreenGraph()
    graph.observe("s:foreign", is_target_app=False)
    graph.record("s1:a", BACK, "s:foreign")
    chosen = pick(graph, "next")
    assert chosen is not None
    assert chosen.type is not ActionType.BACK


class DesktopDriver(FakeDriver):
    """Masaüstü gibi: ana pencerede BACK süreci bitirir (Android'de uygulama arka planda kalır)."""

    def _back_once(self) -> dict[str, Any]:
        if self._running and self._in_foreground and len(self._nav) == 1:
            self._running = self._in_foreground = False
            self._pid = None
            return {}
        return super()._back_once()


def test_full_main_screen_does_not_close_the_app_again_and_again(tmp_path: Path) -> None:
    """2 saatlik Windows koşusunda dolan ana pencere BACK ile 1327 kez kapatılıp yeniden açıldı."""
    model = FakeAppModel.model_validate(
        {
            "app_id": "com.fake.single",
            "start": "main",
            "screens": {
                "main": {"window": "Main", "elements": [{"id": f"b{i}", "text": f"D{i}"} for i in range(4)]}
            },
        }
    )
    _, events, _ = run_fake(
        tmp_path,
        model,
        cfg=explore_config(12),
        strategy=UnvisitedFirst(frozenset(Capability)),
        driver=DesktopDriver(model, FakeClock()),
    )
    planned = [e.data["action"] for e in events if e.kind == "action_planned"]
    backs = [a for a in planned if a["type"] == "back" and a["origin"] == "explorer"]
    assert len(planned) > 100
    assert len(backs) <= 3


class BlindDesktopDriver(DesktopDriver):
    """Ağacı okunamayan tek pencereli uygulama (oyun, henüz kurulmamış Flutter ağacı)."""

    def get_screen(self) -> ScreenState:
        seen = super().get_screen()
        if not seen.is_target_app:
            return seen
        return seen.model_copy(update={"tree_available": False, "elements": ()})


def test_full_blind_screen_does_not_close_the_app_again_and_again(tmp_path: Path) -> None:
    """Gece turu (AppFlowy): öğesi okunamayan ekranda BACK 187 kez uygulamayı kapattı."""
    model = FakeAppModel.model_validate(
        {
            "app_id": "com.fake.blind",
            "start": "main",
            "screens": {"main": {"window": "Main", "elements": [{"id": "a", "text": "A"}]}},
        }
    )
    _, events, _ = run_fake(
        tmp_path,
        model,
        cfg=explore_config(12),
        strategy=UnvisitedFirst(frozenset(Capability)),
        driver=BlindDesktopDriver(model, FakeClock()),
    )
    planned = [e.data["action"] for e in events if e.kind == "action_planned"]
    backs = [a for a in planned if a["type"] == "back" and a["origin"] == "explorer"]
    assert len(planned) > 40
    assert len(backs) <= 3


class GuessOnlyDriver(FakeDriver):
    """AppFlowy: dolu ekrandan yalnız işlevsiz bir yazı bildirildi."""

    def get_screen(self) -> ScreenState:
        screen = super().get_screen()
        guessed = tuple(
            e.model_copy(update={"attributes": {**e.attributes, "tap_guess": True}}) for e in screen.elements
        )
        return screen.model_copy(update={"elements": guessed})


@pytest.mark.parametrize("guess", [True, False])
def test_grid_takes_over_when_only_guessed_labels_are_left(tmp_path: Path, guess: bool) -> None:
    model = FakeAppModel.model_validate(
        {
            "app_id": "com.fake.label",
            "start": "main",
            "screens": {"main": {"window": "Main", "elements": [{"id": "a", "text": "Yeni sürüm"}]}},
        }
    )
    _, events, _ = run_fake(
        tmp_path,
        model,
        cfg=explore_config(12),
        strategy=UnvisitedFirst(frozenset({Capability.UI_TREE})),
        driver=(GuessOnlyDriver if guess else FakeDriver)(model, FakeClock()),
    )
    taps = [
        e.data["action"]["target"]
        for e in events
        if e.kind == "action_planned" and e.data["action"].get("target")
    ]
    assert any(t["class_name"] == "grid" for t in taps) is guess


class UntappableDriver(FakeDriver):
    """Block'Buster, SolitaireCG: dokunmayı kendi işleyen tahta ağaçta tıklanabilir görünmüyor."""

    long_clickable = False

    def get_screen(self) -> ScreenState:
        screen = super().get_screen()
        board = {"clickable": False, "long_clickable": self.long_clickable}
        return screen.model_copy(
            update={"elements": tuple(e.model_copy(update=board) for e in screen.elements)}
        )


class LongPressOnlyDriver(UntappableDriver):
    long_clickable = True


@pytest.mark.parametrize("driver", [UntappableDriver, LongPressOnlyDriver])
def test_board_without_tappable_elements_is_tapped_by_grid(
    tmp_path: Path, driver: type[UntappableDriver]
) -> None:
    model = FakeAppModel.model_validate(
        {
            "app_id": "com.fake.board",
            "start": "main",
            "screens": {"main": {"window": "Main", "elements": [{"id": "tahta", "text": "Puan: 0"}]}},
        }
    )
    _, events, _ = run_fake(
        tmp_path,
        model,
        cfg=explore_config(60),
        strategy=UnvisitedFirst(frozenset(Capability)),
        driver=driver(model, FakeClock()),
    )
    planned = [e.data["action"] for e in events if e.kind == "action_planned"]
    grid = [a for a in planned if a["type"] == "tap" and a["target"]["class_name"] == "grid"]
    idle = [a for a in planned if a["origin"] == "explorer" and a["type"] in {"rotate", "long_press"}]
    assert len(grid) > 3 * len(idle)


def switches(closable: bool) -> FakeAppModel:
    """Ayar ekranı: anahtarlar içeriği değiştirir (donuk değil) ama ekran kimliği aynı kalır."""
    pages = {
        f"set{i}": {
            "window": "Set",
            "back_blocked": True,
            "elements": [
                *([{"id": "done", "text": "Kapat", "goto": "main"}] if closable else []),
                {"id": "s1", "text": f"Bir {i}", "goto": f"set{1 - i}"},
                {"id": "s2", "text": f"İki {i}", "goto": f"set{1 - i}"},
            ],
        }
        for i in range(2)
    }
    main = {"window": "Main", "elements": [{"id": "open", "text": "Ayarlar", "goto": "set0"}]}
    return FakeAppModel.model_validate(
        {"app_id": "com.fake.settings", "start": "main", "screens": {"main": main, **pages}}
    )


def trap_run(tmp_path: Path, model: FakeAppModel, seed: int) -> tuple[list[str], int]:
    """Kurtarma nedenleri ve ayar ekranında art arda geçen en çok aksiyon."""
    _, events, _ = run_fake(
        tmp_path, model, seed=seed, cfg=explore_config(12), strategy=UnvisitedFirst(frozenset(Capability))
    )
    observed = [e.data for e in events if e.kind == "screen_observed"]
    here = {d["screen_hash"] for d in observed if d["window_name"] == "Set"}
    assert len(here) == 1
    longest = streak = 0
    for e in events:
        if e.kind == "recovery" and e.data["reason"] == "trapped_screen":
            streak = 0
        if e.kind == "action_planned" and e.data["action"]["origin"] == "explorer":
            streak = streak + 1 if e.data["action"].get("screen_hash_before") in here else 0
            longest = max(longest, streak)
    return [
        e.data["step"] for e in events if e.kind == "recovery" and e.data["reason"] == "trapped_screen"
    ], longest


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_app_is_restarted_when_a_screen_has_no_exit(tmp_path: Path, seed: int) -> None:
    """Kör tur (Cryptomator): kapanmayan diyalog yüzünden 505 aksiyon aynı ayar ekranında geçti."""
    steps, _ = trap_run(tmp_path, switches(closable=False), seed)
    assert steps == ["restart", "restart"]  # ekran başına en çok iki kez


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_screen_with_a_known_exit_is_not_restarted(tmp_path: Path, seed: int) -> None:
    steps, longest = trap_run(tmp_path, switches(closable=True), seed)
    assert steps == []
    assert longest < 36
