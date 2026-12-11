"""A7 oracle'ları: PRIV-LOG-001/002/003, PRIV-STORE-001/002, INP-LEN-001."""

from __future__ import annotations

from typing import Any

from aegis.core.events import RunEvent
from aegis.core.models import Action, ActionType, Bounds, Locator
from aegis.core.redaction import redaction_token
from aegis.engine.canary import CanaryFactory, CanaryRegistry
from aegis.oracles.base import CanaryLookup
from aegis.oracles.canary_leak import CanaryLeakOracle
from aegis.oracles.input_length import InputLengthOracle
from aegis.oracles.storage_plaintext import StoragePlaintextOracle

from .test_crash import Ctx


class RegCtx(Ctx):
    def __init__(self, registry: CanaryRegistry, actions: list[Action] | None = None) -> None:
        super().__init__()
        self.registry = registry
        self.actions = actions or []

    def canary_registry(self) -> CanaryLookup:
        return self.registry

    def recent_actions(self, n: int) -> list[Action]:
        return self.actions[-n:]


def _registry() -> tuple[CanaryRegistry, str, str]:
    reg = CanaryRegistry(CanaryFactory("abcdef"))
    pwd = reg.issue("password")
    email = reg.issue("email", "valid_value")
    reg.watch_secret("Aegis-2026", "password")
    return reg, pwd, email


def log_match(value: str, own: bool = True, raw: str = "D Login: login …") -> RunEvent:
    return RunEvent(
        seq=4,
        ts=1.0,
        kind="device_event",
        data={
            "event": {
                "type": "log_match",
                "summary": "s",
                "raw": raw,
                "metadata": {"value": value, "tag": "Login", "own": own},
            }
        },
    )


def test_canary_leak_rules_by_kind_and_process() -> None:
    reg, pwd, email = _registry()
    ctx = RegCtx(reg)
    oracle = CanaryLeakOracle()
    [a] = oracle.on_event(ctx, log_match(pwd))
    [b] = oracle.on_event(ctx, log_match(email))
    [c] = oracle.on_event(ctx, log_match(pwd, own=False))
    assert (a.rule_id, b.rule_id, c.rule_id) == ("PRIV-LOG-001", "PRIV-LOG-002", "PRIV-LOG-003")
    assert a.fingerprint_key == "PRIV-LOG-001|log|password"
    assert b.fingerprint_key == "PRIV-LOG-002|log|email"
    assert a.cwe == "CWE-532"
    assert a.extra["tag"] == "Login"
    assert oracle.on_event(ctx, log_match("")) == []


def test_setup_secret_leak_is_password_and_masked() -> None:
    reg, _, _ = _registry()
    token = redaction_token("Aegis-2026")
    # Orkestratör cihaz olayını sır maskeli yazar: oracle belirteci tanımalı.
    [finding] = CanaryLeakOracle().on_event(RegCtx(reg), log_match(token, raw=f"D Login: login demo {token}"))
    assert finding.rule_id == "PRIV-LOG-001"
    assert "setup flow sırrı" in finding.description
    assert "Aegis-2026" not in finding.model_dump_json()


def storage_scan(*hits: dict[str, Any], seq: int = 7) -> RunEvent:
    return RunEvent(
        seq=seq, ts=2.0, kind="storage_scan", data={"trigger": "interval", "scan": {"hits": list(hits)}}
    )


def test_storage_plaintext_rules_and_dedup() -> None:
    reg, pwd, email = _registry()
    ctx = RegCtx(reg)
    oracle = StoragePlaintextOracle()
    hit_pwd = {
        "value": pwd,
        "path": "shared_prefs/login.xml",
        "store": "prefs",
        "location": "pwd",
        "excerpt": "…",
    }
    hit_email = {"value": email, "path": "databases/notes.db", "store": "db", "location": "notes.title"}
    found = oracle.on_event(ctx, storage_scan(hit_pwd, hit_email))
    assert [f.rule_id for f in found] == ["PRIV-STORE-001", "PRIV-STORE-002"]
    assert found[0].fingerprint_key == "PRIV-STORE-001|prefs|password"
    assert found[0].cwe == "CWE-312"
    assert "shared_prefs/login.xml" in found[0].title
    assert oracle.on_event(ctx, storage_scan(hit_pwd, seq=8)) == []  # aynı dosya + değer: tekrar yok
    other_file = {**hit_pwd, "path": "files/draft.txt", "store": "files"}
    [again] = oracle.on_event(ctx, storage_scan(other_file, seq=9))
    assert again.fingerprint_key == "PRIV-STORE-001|files|password"


def test_storage_secret_token_is_password() -> None:
    reg, _, _ = _registry()
    token = redaction_token("Aegis-2026")
    hit = {"value": token, "path": "shared_prefs/login.xml", "store": "prefs"}
    [finding] = StoragePlaintextOracle().on_event(RegCtx(reg), storage_scan(hit))
    assert finding.rule_id == "PRIV-STORE-001"


def _input(action_id: str, payload: str) -> Action:
    bounds = Bounds(x1=0, y1=0, x2=1, y2=1)
    return Action(
        action_id=action_id,
        type=ActionType.INPUT_TEXT,
        target=Locator(resource_id="p:id/title", class_name="E", structural_path="0", bounds=bounds),
        payload=payload,
        payload_id="len.10000",
        origin="fuzzer",
    )


def performed(action_id: str, kept: int | None, text: str | None = None, ok: bool = True) -> RunEvent:
    result: dict[str, Any] = {"action_id": action_id, "ok": ok, "started_at": 0, "ended_at": 1}
    if kept is not None:
        result["achieved"] = {"text_after_length": kept}
    if text is not None:
        result["text_after"] = text
    return RunEvent(seq=3, ts=1.0, kind="action_performed", data={"result": result})


def test_input_length_only_when_not_truncated() -> None:
    reg, _, _ = _registry()
    long = _input("A1", "A" * 10_000)
    short = _input("A2", "A" * 256)
    ctx = RegCtx(reg, [short, long])
    oracle = InputLengthOracle()
    [finding] = oracle.on_event(ctx, performed("A1", 10_000))
    assert finding.rule_id == "INP-LEN-001"
    assert finding.fingerprint_key == "INP-LEN-001|p:id/title"
    assert finding.extra["kept_len"] == 10_000
    assert oracle.on_event(ctx, performed("A1", 5000)) == []  # alan kesti (maxLength var)
    assert oracle.on_event(ctx, performed("A2", 256)) == []  # sınır payload'u değil
    assert oracle.on_event(ctx, performed("A1", None)) == []  # geri okunamadı
    assert len(oracle.on_event(ctx, performed("A1", None, text="A" * 10_000))) == 1
    assert oracle.on_event(ctx, performed("A1", 10_000, ok=False)) == []
    assert oracle.on_event(ctx, performed("A9", 10_000)) == []  # aksiyon bilinmiyor
