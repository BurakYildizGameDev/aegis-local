"""Motorun doğrudan ve RPC sürücüsüyle aynı olayları üretmesini denetler."""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.unit.engine.helpers import run_fake

from aegis.drivers.fake.app_model import FakeAppModel


def test_engine_events_match_with_rpc(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    model = FakeAppModel.model_validate({"app_id": "test.rpc", "start": "home", "screens": {"home": {}}})
    monkeypatch.delenv("AEGIS_TEST_RPC", raising=False)
    run_fake(tmp_path, model, seed=9, name="direct.jsonl")
    monkeypatch.setenv("AEGIS_TEST_RPC", "1")
    run_fake(tmp_path, model, seed=9, name="rpc.jsonl")
    assert (tmp_path / "direct.jsonl").read_bytes() == (tmp_path / "rpc.jsonl").read_bytes()
