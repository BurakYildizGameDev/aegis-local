from __future__ import annotations

import json
from pathlib import Path

import pytest

from aegis.core.events import EventLogError, EventLogWarning, EventReader


def _line(seq: int, kind: str = "telemetry", **extra: object) -> str:
    return json.dumps({"v": 1, "seq": seq, "ts": float(seq), "kind": kind, "data": {}, **extra})


def test_empty_file(tmp_path: Path) -> None:
    path = tmp_path / "e.jsonl"
    path.write_bytes(b"")
    assert list(EventReader(path)) == []


def test_partial_last_line_is_ignored_with_warning(tmp_path: Path) -> None:
    path = tmp_path / "e.jsonl"
    path.write_text(_line(1) + "\n" + _line(2) + "\n" + '{"v": 1, "seq": 3, "ts"', encoding="utf-8")
    with pytest.warns(EventLogWarning, match="yarım"):
        events = list(EventReader(path))
    assert [e.seq for e in events] == [1, 2]


def test_complete_last_line_without_newline(tmp_path: Path) -> None:
    path = tmp_path / "e.jsonl"
    path.write_text(_line(1) + "\n" + _line(2), encoding="utf-8")
    assert [e.seq for e in EventReader(path)] == [1, 2]


def test_corrupt_middle_line_is_an_error(tmp_path: Path) -> None:
    path = tmp_path / "e.jsonl"
    path.write_text(_line(1) + "\n{bozuk\n" + _line(3) + "\n", encoding="utf-8")
    with pytest.raises(EventLogError, match=":2:"):
        list(EventReader(path))


def test_non_object_line_is_an_error(tmp_path: Path) -> None:
    path = tmp_path / "e.jsonl"
    path.write_text("[1, 2]\n", encoding="utf-8")
    with pytest.raises(EventLogError, match="nesnesi"):
        list(EventReader(path))


def test_forward_version_fields_are_ignored(tmp_path: Path) -> None:
    path = tmp_path / "e.jsonl"
    path.write_text(
        json.dumps({"v": 2, "seq": 1, "ts": 0.0, "kind": "telemetry", "data": {}, "trace_id": "x"})
        + "\n"
        + _line(2, trace_id="y")
        + "\n\n",
        encoding="utf-8",
    )
    with pytest.warns(EventLogWarning) as record:
        events = list(EventReader(path))
    assert [e.seq for e in events] == [1, 2]
    messages = [str(w.message) for w in record]
    assert any("v2" in m for m in messages)
    assert sum("trace_id" in m for m in messages) == 1  # aynı alan için tek uyarı


def test_unknown_kind_is_skipped_with_warning(tmp_path: Path) -> None:
    path = tmp_path / "e.jsonl"
    path.write_text(_line(1) + "\n" + _line(2, kind="future_kind") + "\n" + _line(3) + "\n", encoding="utf-8")
    with pytest.warns(EventLogWarning, match="future_kind"):
        events = list(EventReader(path))
    assert [e.seq for e in events] == [1, 3]


def test_valid_json_with_wrong_types_reports_line(tmp_path: Path) -> None:
    path = tmp_path / "e.jsonl"
    path.write_text(
        _line(1) + "\n" + json.dumps({"v": 1, "seq": "x", "ts": 0, "kind": "telemetry", "data": {}}) + "\n",
        encoding="utf-8",
    )
    with pytest.raises(EventLogError, match=":2: geçersiz olay"):
        list(EventReader(path))


def test_crlf_lines(tmp_path: Path) -> None:
    path = tmp_path / "e.jsonl"
    path.write_bytes((_line(1) + "\r\n" + _line(2) + "\r\n").encode())
    assert [e.seq for e in EventReader(path)] == [1, 2]
