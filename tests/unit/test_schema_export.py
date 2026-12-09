from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType

from typer.testing import CliRunner

from aegis.cli.app import app
from aegis.cli.commands.schema import build_schemas

REPO = Path(__file__).resolve().parents[2]
runner = CliRunner()


def _load_check_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "check_schema_adr", REPO / "scripts" / "check_schema_adr.py"
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_committed_schemas_are_up_to_date() -> None:
    result = runner.invoke(app, ["schema", "export", "--check", "--out", str(REPO / "docs" / "schemas")])
    assert result.exit_code == 0, result.output


def test_export_and_check_roundtrip(tmp_path: Path) -> None:
    assert runner.invoke(app, ["schema", "export", "--check", "--out", str(tmp_path)]).exit_code == 1
    written = runner.invoke(app, ["schema", "export", "--out", str(tmp_path)])
    assert written.exit_code == 0
    assert sorted(p.name for p in tmp_path.iterdir()) == sorted(build_schemas())
    assert runner.invoke(app, ["schema", "export", "--check", "--out", str(tmp_path)]).exit_code == 0
    events = json.loads((tmp_path / "events.schema.json").read_text(encoding="utf-8"))
    assert "technical" in events["properties"]["kind"]["enum"]
    assert events["additionalProperties"] is False


def test_schema_adr_check_logic() -> None:
    mod = _load_check_script()
    assert mod.check(["src/aegis/core/models.py"]) is None
    assert mod.check(["docs/schemas/report.schema.json", "docs/adr/0018-yeni.md"]) is None
    assert "ADR" in mod.check(["docs/schemas/report.schema.json"])
    assert "ADR" in mod.check(["docs/schemas/report.schema.json", "docs/adr/README.md"])
    assert mod.main(["x"]) == 2


def test_version_still_works() -> None:
    result = runner.invoke(app, ["--version"])
    assert result.exit_code == 0
    assert result.output.startswith("aegis ")
    assert sys.version_info >= (3, 12)
