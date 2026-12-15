"""Motor RPC arkasındaki sürücüyle (W1 kabulü): determinizm ve koşu ortasında bağlantı kopması."""

from __future__ import annotations

import socket
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from tests.unit.engine.helpers import config, run_fake

from aegis.core.clock import FakeClock
from aegis.core.config import RunConfig
from aegis.core.models import Platform
from aegis.drivers.fake.app_model import load_app_model
from aegis.drivers.fake.driver import FakeDriver
from aegis.drivers.rpc.client import RpcDriverClient
from aegis.drivers.rpc.server import RpcDriverServer

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures" / "fake_apps"
TOKEN = "t" * 32


@pytest.mark.parametrize("app", sorted(p.stem for p in FIXTURES.glob("*.yaml")))
def test_engine_events_match_with_rpc(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, app: str) -> None:
    """Aynı tohumla doğrudan ve RPC arkasındaki sürücü bayt bayt aynı `events.jsonl` üretir."""
    model = load_app_model(FIXTURES / f"{app}.yaml")
    monkeypatch.delenv("AEGIS_TEST_RPC", raising=False)
    run_fake(tmp_path, model, seed=9, name="direct.jsonl")
    monkeypatch.setenv("AEGIS_TEST_RPC", "1")
    run_fake(tmp_path, model, seed=9, name="rpc.jsonl")
    assert (tmp_path / "direct.jsonl").read_bytes() == (tmp_path / "rpc.jsonl").read_bytes()


def test_factory_driver_runs_engine_after_configure(tmp_path: Path) -> None:
    clock = FakeClock()
    model = load_app_model(FIXTURES / "notes.yaml")
    server = RpcDriverServer(
        None,
        TOKEN,
        share_dir=tmp_path,
        work_dir=tmp_path / "agent",
        driver_factory=lambda _config, _seed, _run_id, _artifact: FakeDriver(model, clock),
        platform=Platform.FAKE,
    )
    server.start()
    thread = server.serve_in_thread()
    client = RpcDriverClient("127.0.0.1", server.port, TOKEN, timeout_s=2, share_dir=tmp_path)
    try:
        client.connect()
        client.configure(RunConfig(), 9, "engine-run")
        (tmp_path / "model.yaml").write_text("{}", encoding="utf-8")
        result, events, _ = run_fake(tmp_path, model, seed=9, driver=client)
        assert result.reason == "budget_exhausted"
        assert events[-1].kind == "run_finished"
    finally:
        client.close()
        server.shutdown()
        thread.join(timeout=1)


@pytest.fixture
def remote(tmp_path: Path) -> Iterator[tuple[RpcDriverServer, RpcDriverClient, FakeDriver, FakeClock]]:
    clock = FakeClock()
    driver = FakeDriver(load_app_model(FIXTURES / "notes.yaml"), clock)
    shared = tmp_path / "pay"
    shared.mkdir()
    (shared / "model.yaml").write_text("{}", encoding="utf-8")  # run_fake'in yapı dosyası (FakeDriver okumaz)
    server = RpcDriverServer(driver, TOKEN, share_dir=shared, work_dir=tmp_path / "ajan", takeover_wait_s=0.2)
    server.start()
    thread = server.serve_in_thread()
    client = RpcDriverClient(
        "127.0.0.1", server.port, TOKEN, timeout_s=2, connect_timeout_s=1, share_dir=shared
    )
    client.connect()
    yield server, client, driver, clock
    client.close()
    server.shutdown()
    thread.join(timeout=1)


def _after_actions(driver: FakeDriver, count: int, then: Any) -> None:
    """Sürücünün `count`. aksiyonunda `then()` çağrılır (ajan tarafında, çağrı sürerken)."""
    perform = driver.perform
    seen = 0

    def wrapped(action: Any) -> Any:
        nonlocal seen
        seen += 1
        if seen == count:
            then()
        return perform(action)

    driver.perform = wrapped  # type: ignore[method-assign]


def _run(tmp_path: Path, client: RpcDriverClient, driver: FakeDriver) -> Any:
    """Motor kendi `FakeClock`'unu kurar; ajandaki sürücü aynı saati kullanır (aynı süreç)."""
    return run_fake(
        tmp_path,
        driver.model,
        driver=client,
        cfg=config(duration_s=120),
        on_orchestrator=lambda orch: setattr(driver, "clock", orch.ctx.clock),
    )


def test_agent_dies_mid_run_ends_with_report(tmp_path: Path, remote: Any) -> None:
    """Ajan koşu ortasında kapanırsa: DeviceUnavailable → kurtarma → başarısız → düzgün teardown ve sonuç."""
    server, client, driver, _ = remote
    _after_actions(driver, 15, lambda: threading.Thread(target=server.shutdown).start())
    result, events, _ = _run(tmp_path, client, driver)
    # Kapanma ayrı thread'de sürerken ilk yeniden bağlanma tutabilir (dinleyen soket henüz açık);
    # belirleyici olan son denemenin başarısız olması ve koşunun düzgün bitmesi (CI ubuntu'da yarış).
    recs = [e.data for e in events if e.kind == "recovery" and e.data["reason"] == "driver_error"]
    assert recs
    assert all(r["step"] == "reconnect" for r in recs)
    assert recs[-1]["ok"] is False
    assert result.reason == "driver_unresponsive"
    assert any(e.kind == "phase_changed" and e.data.get("to") == "teardown" for e in events)
    assert events[-1].kind == "run_finished"


def test_connection_drop_mid_run_is_recovered(tmp_path: Path, remote: Any) -> None:
    """Bağlantı bir kez koparsa (ajan yaşıyor) istemci yeniden bağlanır, koşu bütçesini doldurur."""
    server, client, driver, _ = remote

    def drop() -> None:
        conn = server._client
        assert conn is not None
        conn.shutdown(socket.SHUT_RDWR)

    _after_actions(driver, 15, drop)
    result, events, _ = _run(tmp_path, client, driver)
    assert result.reason == "budget_exhausted"
    [rec] = [e.data for e in events if e.kind == "recovery" and e.data["reason"] == "driver_error"]
    assert (rec["step"], rec["ok"]) == ("reconnect", True)
    assert events[-1].kind == "run_finished"
