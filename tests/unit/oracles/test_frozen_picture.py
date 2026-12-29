"""Donmuş oyun görüntüsü (UX-FREEZE-001, ADR 0058)."""

from __future__ import annotations

from typing import Any

from aegis.core.events import RunEvent
from aegis.core.findings import FindingCandidate
from aegis.oracles.frozen_picture import FrozenPictureOracle

from .test_a6_oracles import RecentCtx

GAME = {"window_name": ".Game", "tree_available": False}
STEADY = [(80, 12.0)] * 5
STOPPED = [(0, 0.0)] * 4


def play(
    samples: list[Any], recent: list[RunEvent] | None = None, every_s: float = 8.0
) -> list[FindingCandidate]:
    """Örnek: (yeni kare, kare/sn), ya da `screen_observed` verisi, ya da None (kare ölçülmedi)."""
    oracle, ctx = FrozenPictureOracle(), RecentCtx(recent or [])
    found = []
    for i, sample in enumerate([GAME, None, *samples]):
        if isinstance(sample, dict):
            kind, data = "screen_observed", sample
        else:
            metrics = {} if sample is None else {"surface_new_frames": sample[0], "surface_fps": sample[1]}
            kind, data = "telemetry", {"snapshot": {"pid": 7, "in_foreground": True, "metrics": metrics}}
        found += oracle.on_event(ctx, RunEvent(seq=i + 1, ts=i * every_s, kind=kind, data=data))
    return found


def test_steady_game_that_stops_drawing_is_reported_once() -> None:
    [finding] = play([*STEADY, *STOPPED, *STOPPED])
    assert finding.rule_id == "UX-FREEZE-001"
    assert finding.title == "Oyun görüntüsü dondu (.Game)"


def test_game_that_draws_only_when_touched_is_not_frozen() -> None:
    """Unciv: boşta 0, dokununca 1-2 kare."""
    assert play([(0, 0.0), (2, 1.6), (0, 0.0), (1, 0.0), *STOPPED, *STOPPED]) == []


def test_short_pause_or_one_animation_is_not_enough() -> None:
    assert play([*STEADY, *STOPPED[:2], *STEADY, *STOPPED[:2]]) == []
    assert play([*STEADY[:2], *STOPPED]) == []
    assert play([*STEADY, *STOPPED[:3]], every_s=2.0) == []


def test_freeze_between_two_samples_is_reported() -> None:
    """Koşu 52209503197: donma ölçüm aralığına düştü, o ölçüm tek kare gördü."""
    [finding] = play([*STEADY, (1, 0.0), *STOPPED])
    assert finding.rule_id == "UX-FREEZE-001"
    assert play([*STEADY[:3], (1, 0.0), *STOPPED]) == []
    assert play([*STEADY, (1, 0.0), (1, 0.0), *STOPPED]) == []  # yavaş çiziyor
    assert play([*STEADY, (0, 0.0), (1, 0.0), *STOPPED]) == []  # dokununca çiziyor
    assert play([*STEADY, (1, 0.0), (80, 12.0), *STOPPED]) == []  # sayım baştan


def test_dialog_other_window_or_unmeasured_sample_starts_over() -> None:
    dialog = {"window_name": ".Game", "tree_available": True}
    menu = {"window_name": ".Menu", "tree_available": False}
    for interruption in (dialog, menu, None):
        assert play([*STEADY, interruption, *STOPPED]) == []


def test_freeze_during_an_anr_is_its_symptom() -> None:
    anr = RunEvent(seq=1, ts=1, kind="device_event", data={"event": {"type": "anr"}})
    assert play([*STEADY, *STOPPED], recent=[anr]) == []


def test_game_that_slows_down_before_it_freezes_is_reported() -> None:
    """Koşu 52387486146: yavaş makinede 75, 27, 83, 35 kare, sonra donma."""
    slow = [(27, 4.4), (83, 13.5), (35, 4.9)]
    [finding] = play([*STEADY, *slow, *STOPPED])
    assert finding.rule_id == "UX-FREEZE-001"
    assert play([*[(27, 4.4)] * 8, *STOPPED]) == []  # hiç sürekli çizmedi
    assert play([*STEADY, (12, 2.6), (8, 2.5), *STOPPED]) == []  # Unciv, 52341435626: dokununca çiziyor
    assert play([(80, 12.0), (0, 0.0), (10, 1.6)] * 4 + STOPPED) == []  # dokununca çiziyor
