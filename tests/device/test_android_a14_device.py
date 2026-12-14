"""A14 cihaz ölçütleri — ağ kaosu ve çevrimdışı oynatma gerçek emülatörde (ADR 0033):

- T12 bulunur; bulguda silinen alan ve istisna adı, kanıtta sunucunun gerçek yanıtı vardır,
- X13 bulunur (kapanmayan yüklenme göstergesi),
- kaos fazı dışında hiçbir akış bozulmaz,
- backend kapalıyken kayıttan oynatılan koşu aynı ekranlara ulaşır.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("mitmproxy")

from aegis.cli.network import network_oracles
from aegis.core.events import RunEvent
from aegis.core.models import ActionType
from aegis.drivers.android.adb import AdbClient
from aegis.oracles.crash import CrashOracle

from .test_android_a13_device import (
    AEGIS_APK,
    PKG,
    Scripted,
    _ca_embedded,
    _up,
    capture_run,
    flows,
    network_state,
    running_backend,
)

pytestmark = [
    pytest.mark.device,
    pytest.mark.timeout(300),
    pytest.mark.skipif(not AEGIS_APK.is_file(), reason="AegisTarget derlenmemiş"),
]
SEARCH = [
    (ActionType.TAP, "open_search", {}),
    (ActionType.INPUT_TEXT, f"{PKG}:id/search_query", {"payload": "not"}),
    (ActionType.TAP, f"{PKG}:id/search_button", {}),
]
# Hazır kurallarda sıra tohuma bağlıdır; burada hangi uç noktanın nasıl bozulacağı bellidir.
RULES = """version: 1
rules:
  - id: test.drop_field
    match: {method: GET, path: "/notes", probability: 1}
    effect: {type: json_mutation, op: drop_random_field}
  - id: test.http500
    match: {path: "/search*", probability: 1}
    effect: {type: status, code: 500, body: '{"error":"internal"}'}
"""


@pytest.fixture(autouse=True)
def ca_in_apk() -> None:
    if not _ca_embedded():
        pytest.skip("debug APK'da bu bilgisayarın CA'sı yok (AegisTarget README, `aegis cert export`)")


def chaos_flows(events: list[RunEvent]) -> list[tuple[str, dict[str, Any]]]:
    """(akış olayının yazıldığı faz, akış) — yalnızca bozulmuş akışlar."""
    phase, found = "", []
    for event in events:
        if event.kind == "phase_changed":
            phase = str(event.data["to"])
        elif event.kind == "network_flow" and event.data["flow"].get("chaos"):
            found.append((phase, event.data["flow"]))
    return found


def test_t12_and_x13_are_found_only_with_chaos(adb: AdbClient, tmp_path: Path) -> None:
    before = network_state(adb)
    rules = tmp_path / "rules.yaml"
    rules.write_text(RULES, encoding="utf-8")
    with running_backend():
        report, events = capture_run(
            adb,
            tmp_path / "run",
            AEGIS_APK,
            150,
            strategy=Scripted(list(SEARCH)),
            oracles=[*network_oracles(), CrashOracle()],  # `aegis run` ile aynı sıra
            network={"chaos": {"enabled": True, "rules_file": str(rules)}},
            run={"phases": ["explore", "net_chaos"], "phase_ratios": {"explore": 0.3, "net_chaos": 0.7}},
        )
    assert network_state(adb) == before
    disrupted = chaos_flows(events)
    assert disrupted
    assert {phase for phase, _ in disrupted} <= {"net_chaos", "recover"}  # ölçüt: öteki fazlarda kaos yok

    found = {f.rule_id: f for f in report.findings}
    t12 = found["NET-CHAOS-001"]
    text = f"{t12.title} {t12.description}"
    assert "GET /notes" in text
    assert "items" in text
    assert "JSONException" in text
    assert "SearchActivity" in f"{found['NET-CHAOS-002'].title} {found['NET-CHAOS-002'].description}"
    assert "STAB-CRASH-003" not in found  # açılışta ama kaos yüzünden: "uygulama açılmıyor" denmez

    culprit = next(f for _, f in disrupted if f["path"] == "/notes" and f["chaos"]["field"] == "items")
    assert "items" in json.loads(culprit["chaos"]["original_body_excerpt"])
    assert "items" not in json.loads(culprit["resp_body_excerpt"])


def test_offline_mock_reaches_the_recorded_screens(adb: AdbClient, tmp_path: Path) -> None:
    with running_backend():
        recorded, first = capture_run(
            adb, tmp_path / "online", AEGIS_APK, 35, strategy=Scripted(list(SEARCH))
        )
    if _up():
        pytest.skip("8000 portunda başka bir backend açık; sunucusuz koşu denenemez")
    mitm = next((tmp_path / "online").rglob("flows.mitm"))
    offline, second = capture_run(
        adb,
        tmp_path / "offline",
        AEGIS_APK,
        35,
        strategy=Scripted(list(SEARCH)),
        network={"offline_mock": {"file": str(mitm)}},
    )
    assert ("https", "/search/page", 200) in flows(first)
    assert flows(second) == flows(first)
    windows = [
        {e.data["window_name"] for e in events if e.kind == "screen_observed"} for events in (first, second)
    ]
    assert any("SearchActivity" in str(name) for name in windows[0])
    assert windows[0] <= windows[1]
    assert offline.network["offline_mock"]
    assert "offline_mock" not in recorded.network
