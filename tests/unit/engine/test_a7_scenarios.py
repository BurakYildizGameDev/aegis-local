"""A7 sahte (fake) senaryoları: fuzz + canary + depolama (yol haritası A7 testleri).

- "Uzun girdide çökme yalnızca form gönderilince tetikleniyor" → fuzzer gönderiyor mu?
- Parola sistem loguna (T07) ve düz SharedPreferences'a (T08) yazılıyor → PRIV-LOG-001 / PRIV-STORE-001;
  şifreli depo (negatif kontrol) bulgu üretmiyor.
- `ui_injectable: false` payload UI'a hiç gönderilmiyor (olay günlüğü denetimi).
- Setup flow sırrı olaylara hiçbir yerde düz yazılmıyor; aynı tohum → bayt bayt aynı `events.jsonl`.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from aegis.core.config import RunConfig
from aegis.core.events import RunEvent
from aegis.core.findings import Severity
from aegis.core.severity import SeverityRules
from aegis.drivers.fake.app_model import load_app_model
from aegis.engine.payloads import load_library
from aegis.oracles.base import Oracle
from aegis.oracles.canary_leak import CanaryLeakOracle
from aegis.oracles.crash import CrashOracle
from aegis.oracles.input_length import InputLengthOracle
from aegis.oracles.storage_plaintext import StoragePlaintextOracle

from . import helpers
from .helpers import run_fake

REPO = Path(__file__).resolve().parents[3]
PRIVACY = load_app_model(REPO / "tests" / "fixtures" / "fake_apps" / "privacy.yaml")
LIBRARY = load_library(REPO / "payloads" / "fuzz_payloads.yaml", REPO / "payloads" / "prompt_injection.yaml")
SECRET = "Aegis-2026"
FLOW: dict[str, Any] = {
    "login": {
        "when": ["after_launch", "after_clear_data"],
        "only_if": {"element": {"resource_id": "login_button"}},
        "steps": [
            {"action": "input_text", "locator": {"resource_id": "email"}, "value": "demo@aegis.test"},
            {"action": "input_text", "locator": {"resource_id": "password"}, "value": SECRET, "secret": True},
            {"action": "tap", "locator": {"resource_id": "login_button"}},
        ],
    }
}


@pytest.fixture(autouse=True)
def _rules(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        helpers,
        "RULES",
        SeverityRules(
            {
                "STAB-CRASH-*": Severity.HIGH,
                "PRIV-LOG-001": Severity.HIGH,
                "PRIV-LOG-*": Severity.MEDIUM,
                "PRIV-STORE-001": Severity.HIGH,
                "PRIV-STORE-*": Severity.INFO,
                "INP-LEN-001": Severity.INFO,
            }
        ),
    )


def _oracles() -> list[Oracle]:
    return [CrashOracle(), InputLengthOracle(), CanaryLeakOracle(), StoragePlaintextOracle()]


def _cfg(flows: bool = True, duration: int = 300, **extra: Any) -> RunConfig:
    data: dict[str, Any] = {
        "run": {"duration_s": duration, "settle_ms": 100},
        "explore": {"strategy": "unvisited_first"},
        **extra,
    }
    if flows:
        data["setup_flows"] = FLOW
    config = RunConfig.model_validate(data)
    config._secret_values = (SECRET,) if flows else ()  # ${env:} ile çözülmüş gibi
    return config


def _run(tmp_path: Path, seed: int = 3, **kw: Any) -> tuple[Any, list[RunEvent], Any]:
    from aegis.core.clock import FakeClock
    from aegis.drivers.fake.driver import FakeDriver
    from aegis.engine.strategies.unvisited_first import UnvisitedFirst

    cfg = kw.pop("cfg", None) or _cfg(**kw)
    caps = FakeDriver(PRIVACY, FakeClock()).capabilities()
    return run_fake(
        tmp_path,
        PRIVACY,
        seed=seed,
        cfg=cfg,
        strategy=UnvisitedFirst(caps, cfg.explore),
        oracles=_oracles(),
        payloads=LIBRARY,
        name=f"events_{seed}.jsonl",
    )


def _rules_found(result: Any) -> set[str]:
    return {f.rule_id for f in result.findings}


def test_fuzz_finds_submit_crash_and_privacy_leaks_with_flow(tmp_path: Path) -> None:
    result, events, orch = _run(tmp_path)
    rules = _rules_found(result)
    assert {"STAB-CRASH-001", "PRIV-LOG-001", "PRIV-STORE-001", "INP-LEN-001"} <= rules
    crash = next(f for f in result.findings if f.rule_id == "STAB-CRASH-001")
    assert "IllegalArgumentException" in crash.title
    # Çökme bir gönderim dokunuşundan sonra (girdinin kendisi çökertmez)
    planned = {e.data["action"]["action_id"]: e.data["action"] for e in events if e.kind == "action_planned"}
    crash_seq = crash.first_seen_seq
    last_before = [a for a in planned.values() if a["type"] == "tap"]
    assert any(a.get("params", {}).get("submit") for a in last_before)
    assert crash_seq > 0
    # Fuzz fazı çalıştı ve canary'ler sürücüye bildirildi
    finished = next(e for e in events if e.kind == "run_finished").data
    assert finished["fuzz"]["cases"] > 5
    assert finished["watched_values"] > 1
    assert finished["storage_scans"] >= 1
    assert orch.registry.factory.issued > 0


def test_negative_control_encrypted_prefs_and_no_store_002_on_secure(tmp_path: Path) -> None:
    result, events, _ = _run(tmp_path, seed=5)
    for finding in result.findings:
        if finding.rule_id.startswith("PRIV-STORE"):
            assert "secure_prefs" not in finding.title
    scans = [e for e in events if e.kind == "storage_scan"]
    assert scans
    assert all("secure_prefs" not in str(h) for e in scans for h in e.data["scan"]["hits"])


def test_without_flow_fuzzer_canary_reaches_login_leaks(tmp_path: Path) -> None:
    result, _events, _orch = _run(tmp_path, seed=7, flows=False, duration=120)
    rules = _rules_found(result)
    assert {"PRIV-LOG-001", "PRIV-STORE-001"} <= rules
    leak = next(f for f in result.findings if f.rule_id == "PRIV-LOG-001")
    assert "Agc!" in leak.description  # parola canary'si (setup flow sırrı değil)
    assert "STAB-CRASH-001" not in rules  # giriş geçilemedi: editöre ulaşılamaz


def test_ui_injectable_false_payloads_never_sent(tmp_path: Path) -> None:
    blocked = {p.id for p in LIBRARY.payloads if not p.ui_injectable}
    assert blocked  # kütüphanede en az bir tane var (ctrl.null_byte)
    for seed in (1, 2, 3):
        _, events, _ = _run(tmp_path, seed=seed, duration=200)
        sent = {
            e.data["action"].get("payload_id")
            for e in events
            if e.kind == "action_planned" and e.data["action"]["type"] == "input_text"
        }
        assert not (sent & blocked)
        assert "\x00" not in (tmp_path / f"events_{seed}.jsonl").read_text(encoding="utf-8")


def test_secret_never_written_plain_and_same_seed_same_bytes(tmp_path: Path) -> None:
    a = tmp_path / "a"
    b = tmp_path / "b"
    a.mkdir()
    b.mkdir()
    _run(a, seed=11)
    _run(b, seed=11)
    first = (a / "events_11.jsonl").read_bytes()
    assert first == (b / "events_11.jsonl").read_bytes()
    text = first.decode("utf-8")
    assert SECRET not in text
    assert "***REDACTED:" in text


def test_long_payloads_are_compacted_in_event_log(tmp_path: Path) -> None:
    _, events, _ = _run(tmp_path, seed=3)
    long_inputs = [
        e.data["action"]
        for e in events
        if e.kind == "action_planned" and e.data["action"].get("params", {}).get("payload_truncated")
    ]
    assert long_inputs
    assert all(len(a["payload"]) < 300 and a["params"]["payload_len"] >= 5001 for a in long_inputs)
