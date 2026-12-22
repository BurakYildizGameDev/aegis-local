from __future__ import annotations

import json
from pathlib import Path

import pytest

from aegis.core.clock import FakeClock
from aegis.core.events import EventWriter
from aegis.core.text import clean_data, clean_text
from aegis.drivers.windows.types import RawNode

HALF = "abc" + chr(0xD83D)


@pytest.mark.parametrize("text", ["", "abc", "şğıİ", "👩\u200d👩\u200d👧", "\u202eمرحبا"])
def test_valid_text_is_unchanged(text: str) -> None:
    assert clean_text(text) == text


def test_lone_surrogates_are_replaced() -> None:
    assert clean_text(HALF) == "abc\ufffd"
    assert clean_text(chr(0xDC69) + "x") == "\ufffdx"
    assert clean_text(chr(0xD83D) + chr(0xDC69)) == "👩"  # ayrı okunmuş ama geçerli çift birleşir
    assert clean_data({"a": [HALF, 1, None], "b": (HALF,)}) == {
        "a": ["abc\ufffd", 1, None],
        "b": ["abc\ufffd"],
    }


def test_windows_nodes_carry_clean_text() -> None:
    node = RawNode(50004, name=HALF, value=HALF)
    assert (node.name, node.value) == ("abc\ufffd", "abc\ufffd")


def test_event_log_survives_half_an_emoji(tmp_path: Path) -> None:
    """(W9b, JabRef) Bölünmüş emoji koşuyu motor hatasıyla bitirmişti."""
    path = tmp_path / "events.jsonl"
    with EventWriter(path, FakeClock()) as writer:
        event = writer.emit("technical", {"name": "x", "text": HALF})
        assert event.data["text"] == "abc\ufffd"
    assert json.loads(path.read_text(encoding="utf-8"))["data"]["text"] == "abc\ufffd"
