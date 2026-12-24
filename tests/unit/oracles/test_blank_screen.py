"""Boş kalan oyun ekranı (UX-BLANK-001, ADR 0057)."""

from __future__ import annotations

import pytest

from aegis.engine.blank_watch import BlankWatch
from aegis.oracles.blank_screen import BlankScreenOracle

from .test_a6_oracles import RecentCtx, ev


def test_reported_once_after_a_drawn_window_stays_blank() -> None:
    watch = BlankWatch()
    assert watch.observe(".Game", False, 0, 0) is None
    seen = [watch.observe(".Game", True, 10 + 2 * i, 5 + i) for i in range(10)]
    [found] = [s for s in seen if s is not None]
    assert found == {"window_name": ".Game", "since": 10, "seconds": 10, "actions": 5}
    # İçerik geri gelip ekran yeniden boşalırsa bu yeni bir olaydır.
    watch.observe(".Game", False, 40, 20)
    watch.observe(".Game", True, 41, 21)
    assert watch.observe(".Game", True, 55, 30) is not None


def test_window_that_never_showed_content_is_not_judged() -> None:
    """Ekran görüntüsü yasaklı (FLAG_SECURE) pencere hep siyah görünür."""
    watch = BlankWatch()
    watch.observe(".Menu", False, 0, 0)
    assert all(watch.observe(".Secure", True, i, i) is None for i in range(40))


def test_short_or_untouched_blank_is_loading() -> None:
    watch = BlankWatch()
    watch.observe(".Game", False, 0, 0)
    watch.observe(".Game", True, 1, 1)
    assert watch.observe(".Game", True, 9, 30) is None  # kısa
    assert watch.observe(".Game", True, 30, 3) is None  # az aksiyon


def test_leaving_the_window_restarts_the_clock() -> None:
    watch = BlankWatch()
    watch.observe(".Game", False, 0, 0)
    watch.observe(".Game", True, 1, 1)
    watch.observe(".Launcher", None, 8, 8)
    watch.observe(".Game", True, 9, 9)
    assert watch.observe(".Game", True, 15, 20) is None


def test_repeated_launches_do_not_add_up_to_a_blank_screen() -> None:
    """Plutonic: bileşen fazı oyunu 3 sn'de bir açtı, her açılış birkaç saniye siyahtı (tur 51670565260)."""
    watch = BlankWatch()
    watch.observe(".Game", False, 0, 0)
    for i in range(1, 12):
        watch.restarted()
        assert watch.observe(".Game", True, 3 * i, 2 * i) is None
    # Son açılıştan sonra hâlâ siyahsa bulunur.
    assert watch.observe(".Game", True, 46, 40) is not None


@pytest.mark.parametrize(
    ("after", "suffix"),
    [("background", ": arka plandan dönünce"), ("rotate", ": ekran döndürülünce"), ("", "")],
)
def test_finding_names_the_cause(after: str, suffix: str) -> None:
    event = ev("technical", name="blank_screen", window_name=".Game", seconds=11.0, actions=6, after=after)
    [finding] = BlankScreenOracle().on_event(RecentCtx([]), event)
    assert finding.rule_id == "UX-BLANK-001"
    assert finding.title == f"Ekran boş kaldı (.Game){suffix}"


def test_blank_after_a_crash_is_its_symptom() -> None:
    crash = ev("device_event", event={"type": "crash_native"})
    event = ev("technical", name="blank_screen", window_name=".Game", seconds=11.0, actions=6, after="")
    assert BlankScreenOracle().on_event(RecentCtx([crash]), event) == []
    assert BlankScreenOracle().on_event(RecentCtx([]), ev("technical", name="preflight")) == []
