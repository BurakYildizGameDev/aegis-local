from __future__ import annotations

import pytest

from aegis.drivers.windows.keys import (
    KEY_NAMES,
    KeyEvent,
    chunk_events,
    combo_events,
    parse_combo,
    text_events,
)


def test_key_names_and_parse_combo() -> None:
    assert KEY_NAMES["back"] == 0x1B
    assert KEY_NAMES["home"] == 0x24
    assert KEY_NAMES["f1"] == 0x70
    assert KEY_NAMES["f12"] == 0x7B
    assert parse_combo("ctrl+shift+a") == (0x11, 0x10, 0x41)
    assert parse_combo(" Alt + F4 ") == (0x12, 0x73)


def test_combo_events_order() -> None:
    events = combo_events("ctrl+shift+a")
    assert events == [
        KeyEvent(vk=0x11, up=False),
        KeyEvent(vk=0x10, up=False),
        KeyEvent(vk=0x41, up=False),
        KeyEvent(vk=0x41, up=True),
        KeyEvent(vk=0x10, up=True),
        KeyEvent(vk=0x11, up=True),
    ]


@pytest.mark.parametrize("spec", ["search", "recent", "app_switch", "ctrl+bilinmeyen", "", "ctrl+"])
def test_unknown_or_empty_key_raises(spec: str) -> None:
    with pytest.raises(ValueError, match="tuş"):
        parse_combo(spec)


def test_text_events_turkish_and_surrogate_pair_and_line_endings() -> None:
    turkish = "İğüşöç ĞÜŞÖÇ ı"
    tr_events = text_events(turkish)
    expected_units = [ord(ch) for ch in turkish]
    assert tr_events == [
        ev for unit in expected_units for ev in (KeyEvent(char=unit, up=False), KeyEvent(char=unit, up=True))
    ]

    emoji_events = text_events("🙂")
    assert emoji_events == [
        KeyEvent(char=0xD83D, up=False),
        KeyEvent(char=0xD83D, up=True),
        KeyEvent(char=0xDE42, up=False),
        KeyEvent(char=0xDE42, up=True),
    ]

    line_events = text_events("a\r\nb\rc\nd\te")
    enter_down, enter_up = KeyEvent(vk=0x0D, up=False), KeyEvent(vk=0x0D, up=True)
    tab_down, tab_up = KeyEvent(vk=0x09, up=False), KeyEvent(vk=0x09, up=True)
    assert line_events == [
        KeyEvent(char=ord("a"), up=False),
        KeyEvent(char=ord("a"), up=True),
        enter_down,
        enter_up,
        KeyEvent(char=ord("b"), up=False),
        KeyEvent(char=ord("b"), up=True),
        enter_down,
        enter_up,
        KeyEvent(char=ord("c"), up=False),
        KeyEvent(char=ord("c"), up=True),
        enter_down,
        enter_up,
        KeyEvent(char=ord("d"), up=False),
        KeyEvent(char=ord("d"), up=True),
        tab_down,
        tab_up,
        KeyEvent(char=ord("e"), up=False),
        KeyEvent(char=ord("e"), up=True),
    ]


def test_chunk_events_never_splits_pairs_or_surrogates() -> None:
    assert chunk_events([]) == []

    two_chars = text_events("ab")
    assert chunk_events(two_chars, size=3) == [two_chars[:2], two_chars[2:]]

    with_emoji = text_events("a🙂b")
    assert chunk_events(with_emoji, size=5) == [
        with_emoji[:2],
        with_emoji[2:6],
        with_emoji[6:],
    ]

    boundary = text_events("a" * 127 + "🙂")
    chunks = chunk_events(boundary, size=256)
    assert [len(c) for c in chunks] == [254, 4]
    assert chunks[1] == text_events("🙂")

    with pytest.raises(ValueError, match="parça boyutu"):
        chunk_events(two_chars, size=0)
