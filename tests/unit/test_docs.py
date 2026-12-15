"""Belgelerdeki bağlantılar ve komutlar gerçekten var mı? (A16)"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import typer.main

from aegis.cli.app import app

ROOT = Path(__file__).resolve().parents[2]
PAGES = sorted([ROOT / "README.md", *(ROOT / "docs" / "kullanim").glob("*.md")])
COMMAND = re.compile(r"^(?:uv run )?aegis (.+)$", re.M)


@pytest.mark.parametrize("page", PAGES, ids=lambda p: p.name)
def test_links_lead_somewhere(page: Path) -> None:
    for target in re.findall(r"\]\(([^)#\s]+)(?:#[^)]*)?\)", page.read_text(encoding="utf-8")):
        if "://" not in target:
            assert (page.parent / target).exists(), target


@pytest.mark.parametrize("page", PAGES, ids=lambda p: p.name)
def test_commands_match_the_cli(page: Path) -> None:
    root = typer.main.get_command(app)
    blocks = re.findall(r"```bash\n(.*?)```", page.read_text(encoding="utf-8"), re.S)
    for line in COMMAND.findall("\n".join(blocks).replace("\\\n", " ")):
        words = line.split(" #")[0].split()
        command = root
        while words and words[0] in getattr(command, "commands", {}):
            command = command.commands[words.pop(0)]  # type: ignore[attr-defined]
        known = {o for p in command.params for o in (*p.opts, *p.secondary_opts)}
        options = [w.split("=")[0] for w in words if w.startswith("-")]
        assert set(options) <= known | {"--help"}, line
        takes_argument = any(p.param_type_name == "argument" for p in command.params)
        if words and not words[0].startswith(("-", "...")):
            assert takes_argument, f"{line}: {words[0]!r} bir seçenek adı olmadan verilmiş"
