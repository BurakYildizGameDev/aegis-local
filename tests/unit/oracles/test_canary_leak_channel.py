"""CanaryLeakOracle kanal (log / debug_output / eventlog) parmak izi ve başlık testleri (ADR 0044 §4)."""

from __future__ import annotations

from typing import Any

import pytest

from aegis.core.clock import Clock, FakeClock
from aegis.core.config import RunConfig
from aegis.core.events import RunEvent
from aegis.core.models import Action
from aegis.engine.canary import CanaryFactory, CanaryRegistry
from aegis.oracles.base import CanaryLookup
from aegis.oracles.canary_leak import RULE_FOREIGN, RULE_PASSWORD, CanaryLeakOracle


class _FakeOracleContext:
    def __init__(self, registry: CanaryRegistry) -> None:
        self._config = RunConfig()
        self._clock = FakeClock()
        self._registry = registry

    @property
    def config(self) -> RunConfig:
        return self._config

    @property
    def clock(self) -> Clock:
        return self._clock

    @property
    def app_id(self) -> str | None:
        return "AegisTargetWin"

    def recent_events(self, kinds: set[str], window_s: float) -> list[RunEvent]:
        del kinds, window_s
        return []

    def recent_actions(self, n: int) -> list[Action]:
        del n
        return []

    def canary_registry(self) -> CanaryLookup:
        return self._registry


def _log_match_event(
    seq: int,
    value: str,
    *,
    tag: str,
    own: bool = True,
    channel: str | None = None,
) -> RunEvent:
    meta: dict[str, Any] = {"value": value, "tag": tag, "own": own}
    if channel is not None:
        meta["channel"] = channel
    return RunEvent(
        seq=seq,
        ts=1.0,
        kind="device_event",
        data={
            "event": {
                "type": "log_match",
                "raw": f"login {value}",
                "summary": "izlenen değer görüldü",
                "metadata": meta,
            }
        },
    )


def test_android_log_match_without_channel_keeps_legacy_key_and_title() -> None:
    """Kanal alanı olmayan Android LOG_MATCH olayında anahtar ve başlık biçimi değişmez."""
    registry = CanaryRegistry(CanaryFactory("abc123"))
    pwd = registry.issue("password")
    oracle = CanaryLeakOracle()

    candidates = oracle.on_event(_FakeOracleContext(registry), _log_match_event(1, pwd, tag="LoginActivity"))
    assert len(candidates) == 1
    cand = candidates[0]
    assert cand.rule_id == RULE_PASSWORD
    assert cand.fingerprint_key == "PRIV-LOG-001|log|password"
    assert cand.title == "Parola sistem loguna yazılıyor (LoginActivity)"
    assert "—" not in cand.title
    assert cand.extra["channel"] == "log"
    assert cand.extra["own_process"] is True


@pytest.mark.parametrize(
    ("channel", "expected_suffix"),
    [
        ("debug_output", "— hata ayıklama çıktısı (OutputDebugString)"),
        ("eventlog", "— Windows Event Log"),
    ],
)
def test_windows_channels_set_fingerprint_key_and_title_suffix(
    channel: str,
    expected_suffix: str,
) -> None:
    """Windows kanalları parmak izine kanal adını ve başlığa Türkçe kanal ekini koyar."""
    registry = CanaryRegistry(CanaryFactory("abc123"))
    pwd = registry.issue("password")
    oracle = CanaryLeakOracle()

    event = _log_match_event(2, pwd, tag="AegisTargetWin.exe", own=True, channel=channel)
    candidates = oracle.on_event(_FakeOracleContext(registry), event)

    assert len(candidates) == 1
    cand = candidates[0]
    assert cand.rule_id == RULE_PASSWORD
    assert cand.fingerprint_key == f"PRIV-LOG-001|{channel}|password"
    assert cand.title.endswith(expected_suffix)
    assert cand.extra["channel"] == channel
    assert cand.extra["own_process"] is True


@pytest.mark.parametrize(
    ("channel", "expected_channel", "expected_suffix"),
    [
        (None, "log", None),
        ("debug_output", "debug_output", "— hata ayıklama çıktısı (OutputDebugString)"),
        ("eventlog", "eventlog", "— Windows Event Log"),
    ],
)
def test_foreign_process_emits_priv_log_003_with_channel_in_key(
    channel: str | None,
    expected_channel: str,
    expected_suffix: str | None,
) -> None:
    """own=False eşleşmesi PRIV-LOG-003 üretir ve kanalı parmak izine yazar."""
    registry = CanaryRegistry(CanaryFactory("abc123"))
    pwd = registry.issue("password")
    oracle = CanaryLeakOracle()

    event = _log_match_event(3, pwd, tag="OtherProcess.exe", own=False, channel=channel)
    candidates = oracle.on_event(_FakeOracleContext(registry), event)

    assert len(candidates) == 1
    cand = candidates[0]
    assert cand.rule_id == RULE_FOREIGN
    assert cand.fingerprint_key == f"PRIV-LOG-003|{expected_channel}|password"
    assert cand.extra["channel"] == expected_channel
    assert cand.extra["own_process"] is False
    if expected_suffix is None:
        assert "—" not in cand.title
    else:
        assert cand.title.endswith(expected_suffix)
