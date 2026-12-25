"""Cihaz koşu ortasında koparsa sonuç "temiz" görünmez: çıkış kodu 2, raporda açık not."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from aegis.cli.app import app
from aegis.core.errors import DriverError, ExitCode
from aegis.core.models import ScreenState
from aegis.drivers.fake.driver import FakeDriver

NOTES = Path(__file__).resolve().parents[2] / "fixtures" / "fake_apps" / "notes.yaml"


@pytest.mark.parametrize("lost", [True, False])
def test_lost_device_is_not_a_clean_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, lost: bool) -> None:
    calls = 0
    real = FakeDriver.get_screen

    def get_screen(self: FakeDriver) -> ScreenState:
        nonlocal calls
        calls += 1
        if lost and calls == 5:
            raise DriverError("device 'emulator-5554' not found")
        return real(self)

    monkeypatch.setattr(FakeDriver, "get_screen", get_screen)
    args = ["run", "-p", "fake", "-a", str(NOTES), "-d", "20", "--fail-on", "none", "-o", str(tmp_path)]
    result = CliRunner().invoke(app, args)
    assert result.exit_code == (ExitCode.TOOL_ERROR if lost else ExitCode.OK), result.output
    [path] = tmp_path.rglob("report.json")
    limits = json.loads(path.read_text(encoding="utf-8"))["limitations"]
    assert any(note.startswith("Koşu yarıda kaldı: cihaz") for note in limits) is lost
