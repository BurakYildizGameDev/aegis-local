"""A14: NET-CHAOS-001/002'nin kararları (ADR 0033). Motorla birlikte: `engine/test_net_chaos.py`."""

from __future__ import annotations

from typing import Any

import pytest

from aegis.core.events import RunEvent
from aegis.core.findings import Confidence
from aegis.oracles.crash import CrashOracle
from aegis.oracles.network.chaos_resilience import LOADING_EVENT, ChaosResilienceOracle

from .test_crash import Ctx

CAUSE: dict[str, Any] = {
    "seq": 5,
    "flow_id": "N000004",
    "method": "GET",
    "host": "api.test",
    "path_template": "/notes",
    "rule_id": "chaos.null_field",
    "effect": "json_mutation",
    "field": "items[].title",
    "detail": "`items[].title` alanı null yapıldı",
    "after_s": 1.25,
}


def crash(raw: str, **data: Any) -> RunEvent:
    event = {"type": "crash_managed", "timestamp": 1.0, "summary": raw.splitlines()[0], "raw": raw}
    return RunEvent(v=1, seq=9, ts=1.0, kind="device_event", data={"event": event, **data})


def stack(error: str) -> str:
    return f"{error}\n\tat com.t.Notes.show(Notes.kt:12)\n"


@pytest.mark.parametrize(
    ("error", "confidence"),
    [
        ("com.squareup.moshi.JsonDataException: Required value 'x' missing", Confidence.CONFIRMED),
        ("kotlinx.serialization.MissingFieldException: Field 'x' is required", Confidence.CONFIRMED),
        ("java.net.SocketTimeoutException: timeout", Confidence.CONFIRMED),
        ("java.lang.NullPointerException: title must not be null", Confidence.CONFIRMED),  # alanın adı
        ("java.lang.NullPointerException", Confidence.LIKELY),  # yalnızca zaman yakınlığı
        ("java.lang.IllegalStateException: subtitle", Confidence.LIKELY),  # "title" sözcük olarak yok
    ],
)
def test_confidence_follows_the_link_to_the_response(error: str, confidence: Confidence) -> None:
    (found,) = ChaosResilienceOracle().on_event(Ctx(), crash(stack(error), chaos=[CAUSE]))
    assert found.confidence is confidence
    assert found.related_seqs == (9, 5)
    assert "`chaos.null_field` → `items[].title` alanı null yapıldı" in found.description
    assert "1.2 sn sonra" in found.description


def test_crash_rule_joins_the_same_finding() -> None:
    event = crash(stack("java.lang.NullPointerException"), chaos=[CAUSE], context="launch")
    ctx = Ctx()
    (network,) = ChaosResilienceOracle().on_event(ctx, event)
    (plain,) = CrashOracle().on_event(ctx, event)
    assert network.merge_key == plain.merge_key
    assert network.merge_key is not None
    assert (plain.rule_id, plain.origin) == ("STAB-CRASH-001", "network")  # "açılışta çökme" değil


def test_nothing_without_a_disrupted_response() -> None:
    oracle, ctx = ChaosResilienceOracle(), Ctx()
    assert oracle.on_event(ctx, crash(stack("org.json.JSONException: x"))) == []
    ignored = crash(stack("org.json.JSONException: x"), chaos=[CAUSE], ignored="background_start")
    assert oracle.on_event(ctx, ignored) == []
    flow = RunEvent(v=1, seq=1, ts=0, kind="network_flow", data={"chaos": [CAUSE]})
    assert oracle.on_event(ctx, flow) == []


def test_endless_loading() -> None:
    data = {"name": LOADING_EVENT, "window_name": ".Feed", "waited_s": 15.2, "chaos": [CAUSE]}
    event = RunEvent(v=1, seq=3, ts=0, kind="technical", data=data)
    (found,) = ChaosResilienceOracle().on_event(Ctx(), event)
    assert (found.rule_id, found.confidence) == ("NET-CHAOS-002", Confidence.POSSIBLE)
    assert "15.2 sn" in found.description
