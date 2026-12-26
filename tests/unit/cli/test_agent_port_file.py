"""`aegis agent serve --port-file`: dosya göründüğünde doludur."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from aegis.cli.commands import agent


def test_port_file_is_complete_when_it_appears(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    target = tmp_path / "ajan" / "agent.port"
    seen: list[tuple[bool, str]] = []
    replace = os.replace

    def spy(src: Path, dst: Path) -> None:
        seen.append((target.exists(), Path(src).read_text(encoding="ascii")))
        replace(src, dst)

    monkeypatch.setattr(agent.os, "replace", spy)
    agent._write_port(target, 50887)
    assert seen == [(False, "50887")]
    assert target.read_text(encoding="ascii") == "50887"
    assert [p.name for p in target.parent.iterdir()] == ["agent.port"]
