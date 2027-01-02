from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from click import unstyle
from typer.testing import CliRunner

from aegis.cli.app import app
from aegis.cli.commands import replay as replay_mod
from aegis.core.clock import FakeClock
from aegis.core.errors import DeviceUnavailable
from aegis.core.models import PreflightCheck, PreflightReport
from aegis.core.rundir import RunDir
from aegis.drivers.android import emulator
from aegis.drivers.android.emulator import EmulatorHandle
from aegis.drivers.fake.driver import FakeDriver

REPO = Path(__file__).resolve().parents[3]
MODEL = REPO / "tests" / "fixtures" / "fake_apps" / "notes.yaml"
runner = CliRunner()


def _run(tmp_path: Path) -> RunDir:
    result = runner.invoke(
        app,
        [
            "run",
            "--platform",
            "fake",
            "--artifact",
            str(MODEL),
            "--duration",
            "120",
            "--out",
            str(tmp_path / "original"),
        ],
    )
    assert result.exit_code == 1, result.output
    [path] = list((tmp_path / "original").iterdir())
    return RunDir(path)


@pytest.mark.parametrize("avd_in_run", [True, False])
def test_source_config_keeps_run_avd_and_duration(tmp_path: Path, avd_in_run: bool) -> None:
    source = _run(tmp_path)
    manifest: dict[str, Any] = json.loads(source.manifest_path.read_text(encoding="utf-8"))
    config_data = manifest["config"]
    config_data["run"]["duration_s"] = 120
    config_data["platform"]["android"]["avd_name"] = None
    if avd_in_run:
        config_data["platform"]["android"]["avd_name"] = "run-avd"
    manifest["config"] = config_data
    source.manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    config = tmp_path / "config.yaml"
    config.write_text("platform:\n  android:\n    avd_name: config-avd\n", encoding="utf-8")

    loaded = replay_mod._source(source.root, config, None, None).config
    assert loaded.run.duration_s == 120
    expected_avd = "run-avd" if avd_in_run else "config-avd"
    assert loaded.platform.android.avd_name == expected_avd


@pytest.mark.parametrize("command", ["replay", "minimize"])
def test_preflight_block_stops_command_and_closes_session(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, command: str
) -> None:
    source = _run(tmp_path)
    report = json.loads(source.report_json_path.read_text(encoding="utf-8"))
    finding = report["findings"][0]["finding_id"]
    closed: list[bool] = []
    wider: list[bool] = []

    check = PreflightCheck(
        name="device", ok=False, severity="blocker", detail="cihaz hazır değil", fix_hint="adb'yi açın"
    )
    monkeypatch.setattr(FakeDriver, "preflight", lambda _self: PreflightReport(checks=(check,)))
    monkeypatch.setattr(replay_mod._Session, "close", lambda _self: closed.append(True))
    monkeypatch.setattr(replay_mod, "_wider", lambda *args: wider.append(True))
    args = [command, str(source.root), "--out", str(tmp_path / command)]
    if command == "replay":
        args += ["--until", finding]
    else:
        args += ["--finding", finding]
    result = runner.invoke(app, args)
    output = unstyle(result.output)
    assert result.exit_code == 4
    assert "cihaz hazır değil" in output
    assert "adb'yi açın" in output
    assert "yeniden üretildi" not in output
    assert "üretilmedi" not in output
    assert len(wider) == 1
    assert output.count("deneme") == 0  # engelden sonra hiçbir zincir oynatılmaz
    assert closed == [True]


class _Dead:
    returncode = 7

    def poll(self) -> int:
        return self.returncode


@pytest.mark.parametrize(
    ("log", "expected"),
    [
        ("ERROR        | Unknown AVD name [x], use -list-avds\n", "ANDROID_AVD_HOME"),
        ("error while loading shared libraries: libpulse.so.0\n", "libpulse.so.0"),
        (None, "çıkış kodu 7"),
        ("INFO | starting\n", "çıkış kodu 7"),
    ],
)
def test_dead_emulator_message_uses_log_detail(tmp_path: Path, log: str | None, expected: str) -> None:
    path = tmp_path / "emulator.log"
    if log is not None:
        path.write_text(log, encoding="utf-8")
    handle = EmulatorHandle("x", "emulator-5554", True, _Dead(), path if log is not None else None)  # type: ignore[arg-type]
    with pytest.raises(DeviceUnavailable) as error:
        emulator.wait_boot(object(), 2, clock=FakeClock(), handle=handle)  # type: ignore[arg-type]
    assert expected in str(error.value)


def test_dead_emulator_error_is_limited_to_300_chars(tmp_path: Path) -> None:
    path = tmp_path / "emulator.log"
    path.write_text("ERROR | " + "x" * 400, encoding="utf-8")
    handle = EmulatorHandle("x", "emulator-5554", True, _Dead(), path)  # type: ignore[arg-type]
    with pytest.raises(DeviceUnavailable) as error:
        emulator.wait_boot(object(), 2, clock=FakeClock(), handle=handle)  # type: ignore[arg-type]
    assert len(str(error.value).split(": ", 1)[1].split(" (log:", 1)[0]) == 300
