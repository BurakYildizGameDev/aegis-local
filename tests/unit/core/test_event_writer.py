from __future__ import annotations

import json
from pathlib import Path

import pytest

from aegis.core.clock import FakeClock
from aegis.core.events import EVENT_KINDS, EventReader, EventWriter


def test_writes_sequential_events_with_relative_ts(tmp_path: Path) -> None:
    clock = FakeClock(start=100.0)
    path = tmp_path / "events.jsonl"
    with EventWriter(path, clock) as writer:
        assert writer.write("run_started", {"master_seed": 42}) == 1
        clock.advance(1.25)
        assert writer.write("action_performed") == 2
        assert writer.last_seq == 2
    lines = path.read_text(encoding="utf-8").splitlines()
    assert [json.loads(line)["seq"] for line in lines] == [1, 2]
    assert json.loads(lines[1]) == {"v": 1, "seq": 2, "ts": 1.25, "kind": "action_performed", "data": {}}
    assert [e.kind for e in EventReader(path)] == ["run_started", "action_performed"]


def test_unknown_kind_rejected(tmp_path: Path) -> None:
    with (
        EventWriter(tmp_path / "e.jsonl", FakeClock()) as writer,
        pytest.raises(ValueError, match="bilinmeyen"),
    ):
        writer.write("made_up_kind", {})


def test_required_kinds_registered() -> None:
    assert {"technical", "finding_minimized", "run_started", "run_finished"} <= EVENT_KINDS


def test_refuses_to_overwrite_existing_log(tmp_path: Path) -> None:
    path = tmp_path / "e.jsonl"
    path.write_text("", encoding="utf-8")
    with pytest.raises(FileExistsError):
        EventWriter(path, FakeClock())


def test_write_after_close_and_double_close(tmp_path: Path) -> None:
    writer = EventWriter(tmp_path / "e.jsonl", FakeClock(), fsync_every=1)
    writer.write("technical", {"name": "x"})
    writer.close()
    writer.close()  # idempotent
    with pytest.raises(ValueError, match="kapalı"):
        writer.write("technical", {})


def test_invalid_fsync_every(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="fsync_every"):
        EventWriter(tmp_path / "e.jsonl", FakeClock(), fsync_every=0)


def test_fsync_every_n(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[int] = []
    monkeypatch.setattr("aegis.core.events.os.fsync", lambda fd: calls.append(fd))
    with EventWriter(tmp_path / "e.jsonl", FakeClock(), fsync_every=3) as writer:
        for _ in range(7):
            writer.write("telemetry", {})
        assert len(calls) == 2
    assert len(calls) == 3  # kapanışta


def test_fsync_failure_does_not_stop_the_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """GitHub koşusu 51839362958: disk işlemeyi reddetti (EBADF), yazma çalıştığı hâlde koşu düştü."""

    def refuse(fd: int) -> None:
        raise OSError(9, "Bad file descriptor")

    monkeypatch.setattr("aegis.core.events.os.fsync", refuse)
    path = tmp_path / "e.jsonl"
    with EventWriter(path, FakeClock(), fsync_every=1) as writer:
        writer.write("technical", {"name": "a"})
        writer.write("technical", {"name": "b"})
    assert len(path.read_text(encoding="utf-8").splitlines()) == 2
