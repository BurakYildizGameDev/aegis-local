"""Android sürücü ajan fabrikasının cihazsız sınır testleri."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from tests.unit.android.fakes import FakeAdb

from aegis.core.config import RunConfig
from aegis.drivers.android.agent import AndroidDriverFactory
from aegis.drivers.android.emulator import EmulatorHandle
from aegis.drivers.rpc.server import AgentClock


def test_factory_uses_run_guard_path_and_unrestored_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    work_dir = tmp_path / "work"
    old_run = work_dir / "old"
    old_run.mkdir(parents=True)
    (old_run / "device_state_guard.json").write_text(
        '{"entries": [{"key": "x"}], "restored": false}', encoding="utf-8"
    )
    captured: dict[str, Any] = {}
    monkeypatch.setattr(
        "aegis.drivers.android.agent.select_device",
        lambda _config, _log_dir: (FakeAdb(), None),
    )

    def build(*args: Any, **kwargs: Any) -> object:
        captured["args"] = args
        captured.update(kwargs)
        return object()

    monkeypatch.setattr("aegis.drivers.android.agent.AndroidDriver", build)
    factory = AndroidDriverFactory(work_dir, AgentClock())
    factory(RunConfig(), 4, "new-run")
    assert captured["args"][4] == work_dir / "new-run" / "device_state_guard.json"
    assert captured["args"][5] == "new-run"
    assert captured["unrestored_runs"] == [old_run]


def test_factory_close_kills_owned_emulator(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    adb = FakeAdb()
    handle = EmulatorHandle("aegis", "emulator-5554", owned=True)
    monkeypatch.setattr("aegis.drivers.android.agent.select_device", lambda _config, _log_dir: (adb, handle))
    monkeypatch.setattr("aegis.drivers.android.agent.AndroidDriver", lambda *_args, **_kwargs: object())
    killed: list[tuple[object, object]] = []
    monkeypatch.setattr("aegis.drivers.android.agent.kill", lambda device, emu: killed.append((device, emu)))
    factory = AndroidDriverFactory(tmp_path, AgentClock())
    factory(RunConfig(), 1, "run")
    factory.close()
    assert killed == [(adb, handle)]
