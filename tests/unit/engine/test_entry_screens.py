"""Takılan keşif, bileşen fazında açıldığı görülen sayfaları kullanır (ADR 0081)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from aegis.core.hints import DynamicHints, StaticResult
from aegis.core.models import Action, ActionType
from aegis.engine.entry_screens import MIN_LEFT_S, STALE_S, EntryScreens
from aegis.engine.orchestrator import Orchestrator

from .helpers import config, run_fake
from .test_component_fuzzer import APP, hint, setup
from .test_stress import _button, _win_screen

HINTS = DynamicHints(exported_components=(hint("com.x.Settings"), hint("com.x.About"), hint("com.x.Main")))
MODEL: dict[str, Any] = {
    "app_id": "com.x",
    "start": "main",
    "screens": {
        "main": {"window": "com.x.Main", "elements": [{"id": "a"}, {"id": "b"}]},
        "settings": {"window": "com.x.Settings", "elements": [{"id": "s", "goto": "deep"}, {"id": "t"}]},
        "deep": {"window": "com.x.Deep", "elements": [{"id": "d"}]},
        "about": {"window": "com.x.About", "elements": [{"id": "v", "type": "text", "text": "Sürüm"}]},
    },
    "components": {"com.x.Settings": "settings", "com.x.About": "about"},
}


def test_stale_exploration_opens_a_page_seen_in_the_component_phase(tmp_path: Path) -> None:
    def wire(orch: Orchestrator) -> None:
        orch.static = lambda: StaticResult(app=APP, hints=HINTS)
        orch.component_setup = setup()

    _, events, _ = run_fake(tmp_path, MODEL, cfg=config(duration_s=300), on_orchestrator=wire)
    opened = [
        e.data["action"]["params"]["component"]
        for e in events
        if e.kind == "action_planned" and e.data["action"].get("params", {}).get("entry_screen")
    ]
    assert opened == ["com.x.Settings"]  # denetimi olmayan "Hakkında" açılmaz, sayfa bir kez açılır
    windows = {e.data["window_name"] for e in events if e.kind == "screen_observed"}
    assert "com.x.Deep" in windows  # keşif o sayfadan ilerledi


def _start(component: str = "com.x.Settings", **params: Any) -> Action:
    return Action(
        action_id="",
        type=ActionType.START_COMPONENT,
        params={"component": component, "kind": "activity", **params},
        origin="static",
    )


def _page(window: str) -> Any:
    controls = (_button(), _button())
    return _win_screen(False).model_copy(
        update={"screen_hash": window, "window_name": window, "elements": controls}
    )


@pytest.mark.parametrize(
    ("action", "window", "now", "left", "opens"),
    [
        (_start(), "Settings", STALE_S, 100.0, True),
        (_start(), "Settings", STALE_S - 1, 100.0, False),  # henüz takılmadı
        (_start(), "Settings", STALE_S, MIN_LEFT_S - 1, False),  # faz bitiyor
        (_start(), "Main", STALE_S, 100.0, False),  # keşif bu pencereyi biliyor
        (_start(extras=[{"key": "id", "type": "string", "value": ""}]), "Settings", STALE_S, 100.0, False),
    ],
)
def test_when_a_page_is_opened(action: Action, window: str, now: float, left: float, opens: bool) -> None:
    entries = EntryScreens()
    entries.note(action, _page(window))
    assert entries.next_action(_page("Main"), 0.0, 200.0) is None
    chosen = entries.next_action(_page("Main"), now, left)
    assert (chosen is not None) is opens
