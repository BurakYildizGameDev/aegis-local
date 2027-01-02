"""Kaos ve çevrimdışı oynatma mitmproxy eklentilerinin birim testleri (ADR 0033)."""

from __future__ import annotations

import asyncio
import gzip
import json
import logging
import time
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("mitmproxy")

from mitmproxy import http, websocket
from mitmproxy.flow import Error
from mitmproxy.io import FlowWriter
from mitmproxy.test import tflow

from aegis.core.config import MockMissing
from aegis.core.errors import ConfigError
from aegis.core.network import ChaosPin
from aegis.network.addon_chaos import ChaosAddon
from aegis.network.addon_replay import MOCK_KEY, ReplayAddon, load_recording, recording_parts
from aegis.network.chaos import CHAOS_KEY, ChaosEngine, ChaosRules, load_chaos_rules


def _chaos_addon(
    *effects: dict[str, Any],
    seed: int = 1,
    pin: ChaosPin | None = None,
    active: bool = True,
    **match: Any,
) -> ChaosAddon:
    rules = [
        {"id": f"t.r{i}", "match": {"probability": 1.0, **match}, "effect": effect}
        for i, effect in enumerate(effects)
    ]
    engine = ChaosEngine(ChaosRules.model_validate({"version": 1, "rules": rules}), seed, pin=pin)
    addon = ChaosAddon(engine)
    addon.active = active
    return addon


def _http_flow(
    *,
    method: str = "GET",
    host: str = "api.test",
    port: int = 443,
    path: str = "/notes",
    req_body: bytes = b"",
    status: int | None = None,
    resp_body: bytes = b"",
    resp_headers: dict[str, str] | list[tuple[str, str]] | None = None,
) -> http.HTTPFlow:
    flow = tflow.tflow()
    flow.request.method = method
    flow.request.host = host
    flow.request.port = port
    flow.request.path = path
    flow.request.content = req_body
    if status is not None:
        headers = http.Headers(
            [(k.encode("utf-8"), v.encode("utf-8")) for k, v in resp_headers]
            if isinstance(resp_headers, list)
            else [(k.encode("utf-8"), v.encode("utf-8")) for k, v in (resp_headers or {}).items()]
        )
        flow.response = http.Response.make(status, resp_body, headers)
    return flow


def _play_chaos(
    addon: ChaosAddon,
    flow: http.HTTPFlow,
    response: http.Response,
) -> http.HTTPFlow:
    addon.request(flow)
    flow.response = response
    asyncio.run(addon.response(flow))
    return flow


def _write_mitm(path: Path, *flows: Any) -> Path:
    with path.open("wb") as fh:
        writer = FlowWriter(fh)
        for flow in flows:
            writer.add(flow)
    return path


# ---------------------------------------------------------------- ChaosAddon
def test_chaos_inactive_and_midflight_transitions_leave_response_intact() -> None:
    """Kaos kapalıyken ya da istek ortasında açılıp kapanınca yanıt bozulmaz."""
    addon = _chaos_addon({"type": "status", "code": 500, "body": "hata"}, active=False)

    # 1. Kaos tamamen kapalı
    idle = _play_chaos(addon, _http_flow(), http.Response.make(200, b"tamam"))
    assert idle.response is not None
    assert idle.response.status_code == 200
    assert idle.response.content == b"tamam"
    assert CHAOS_KEY not in idle.metadata

    # 2. İstek kaos açılmadan başladı, yanıt gelmeden kaos açıldı
    before_on = _http_flow()
    addon.request(before_on)
    addon.active = True
    before_on.response = http.Response.make(200, b"onceki")
    asyncio.run(addon.response(before_on))
    assert before_on.response.status_code == 200
    assert before_on.response.content == b"onceki"
    assert CHAOS_KEY not in before_on.metadata

    # 3. İstek kaos açıkken başladı, yanıt gelmeden kaos kapandı
    turned_off = _http_flow()
    addon.request(turned_off)
    addon.active = False
    turned_off.response = http.Response.make(200, b"kurtarma")
    asyncio.run(addon.response(turned_off))
    assert turned_off.response.status_code == 200
    assert turned_off.response.content == b"kurtarma"
    assert CHAOS_KEY not in turned_off.metadata


@pytest.mark.parametrize(
    "host",
    [
        "connectivitycheck.gstatic.com",
        "play.googleapis.com",
        "Clients3.Google.COM.",
        "android.com",
        "aegis-proxy.invalid",
        "probe.invalid",
    ],
)
def test_chaos_leaves_system_and_tool_hosts_untouched(host: str) -> None:
    """Sistem servisleri ve araç adresleri kaos kurallarından etkilenmez."""
    addon = _chaos_addon({"type": "status", "code": 500, "body": "bozuk"})
    flow = _play_chaos(addon, _http_flow(host=host), http.Response.make(204, b""))
    assert flow.response is not None
    assert flow.response.status_code == 204
    assert flow.response.content == b""
    assert CHAOS_KEY not in flow.metadata


def test_chaos_unmatched_host_path_and_content_type_pass_untouched() -> None:
    """Kural kapsamı dışındaki sunucu veya eşleşmeyen istek bozulmadan geçer."""
    addon = _chaos_addon(
        {"type": "status", "code": 503, "body": "kapali"},
        host="api.target.test",
        path="/v1/*",
        content_type="application/json",
    )
    unmatched = [
        (_http_flow(host="cdn.other.test", path="/v1/notes"), "application/json"),
        (_http_flow(host="api.target.test", path="/health"), "application/json"),
        (_http_flow(host="api.target.test", path="/v1/notes"), "text/html; charset=utf-8"),
    ]
    for flow, content_type in unmatched:
        _play_chaos(addon, flow, http.Response.make(200, b"ozgun", {"content-type": content_type}))
        assert flow.response is not None
        assert flow.response.status_code == 200
        assert flow.response.content == b"ozgun"
        assert CHAOS_KEY not in flow.metadata

    # Sorgu parametresi ve charset bilgisi ayıklanarak eşleşen istek bozulur.
    matched = _play_chaos(
        addon,
        _http_flow(host="api.target.test", path="/v1/notes?page=2"),
        http.Response.make(200, b'{"ok": true}', {"content-type": "application/json; charset=utf-8"}),
    )
    assert matched.response is not None
    assert matched.response.status_code == 503
    assert matched.response.content == b"kapali"
    assert matched.metadata[CHAOS_KEY]["status"] == 200


def test_chaos_status_effect_rewrites_response_and_preserves_original_and_request() -> None:
    """Durum kodu bozulması yanıtı değiştirir, sunucu özgününü saklar ve isteğe dokunmaz."""
    json_500 = _chaos_addon({"type": "status", "code": 500, "body": '{"error":"internal"}'})
    flow = _http_flow(method="POST", path="/submit", req_body=b"giden")
    flow.request.headers["x-req"] = "sabit"
    req_before = (
        flow.request.method,
        flow.request.path,
        flow.request.content,
        flow.request.headers["x-req"],
    )

    _play_chaos(json_500, flow, http.Response.make(200, b"duz metin", {"x-orig": "1"}))
    assert flow.response is not None
    assert flow.response.status_code == 500
    assert flow.response.reason == "Internal Server Error"
    assert flow.response.headers["content-type"] == "application/json"
    assert flow.response.content == b'{"error":"internal"}'
    assert (
        flow.request.method,
        flow.request.path,
        flow.request.content,
        flow.request.headers["x-req"],
    ) == req_before

    note = flow.metadata[CHAOS_KEY]
    assert note["rule_id"] == "t.r0"
    assert note["effect"] == "status"
    assert note["status"] == 200
    assert note["body"] == b"duz metin"
    assert ["x-orig", "1"] in note["headers"]

    # Özel başlıklı ve boş gövdeli 429 yanıtı
    rate_limit = _chaos_addon({"type": "status", "code": 429, "headers": {"Retry-After": "120"}})
    limited = _play_chaos(rate_limit, _http_flow(), http.Response.make(200, b"dolu"))
    assert limited.response is not None
    assert limited.response.status_code == 429
    assert limited.response.reason == "Too Many Requests"
    assert limited.response.headers["retry-after"] == "120"
    assert limited.response.content == b""


def test_chaos_mutates_gzipped_json_and_strips_content_encoding() -> None:
    """Sıkıştırılmış JSON yanıtı açılarak bozulur ve content-encoding başlığı kaldırılır."""
    addon = _chaos_addon({"type": "json_mutation", "op": "null_field"})
    original = b'{"id": 7}'
    compressed = gzip.compress(original)
    response = http.Response.make(200, b"", {"content-type": "application/json; charset=utf-8"})
    response.headers["content-encoding"] = "gzip"
    response.raw_content = compressed
    response.headers["content-length"] = str(len(compressed))

    flow = _play_chaos(addon, _http_flow(), response)
    assert flow.response is not None
    assert flow.response.content is not None
    assert flow.response.headers.get("content-encoding") is None
    assert flow.response.raw_content == flow.response.content
    assert json.loads(flow.response.content) == {"id": None}
    assert flow.metadata[CHAOS_KEY]["body"] == original
    assert flow.metadata[CHAOS_KEY]["field"] == "id"


def test_chaos_kill_effect_kills_flow_and_records_original_response() -> None:
    """Bağlantı kesme kuralı akışı sonlandırır, sunucunun özgün yanıtını üst veride tutar."""
    addon = _chaos_addon({"type": "kill_connection"})
    flow = _play_chaos(addon, _http_flow(), http.Response.make(200, b'{"ok": true}'))
    assert flow.error is not None
    assert flow.error.msg == Error.KILLED_MESSAGE
    assert not flow.killable
    note = flow.metadata[CHAOS_KEY]
    assert note["effect"] == "kill_connection"
    assert note["status"] == 200
    assert note["body"] == b'{"ok": true}'


def test_chaos_delay_effect_waits_without_altering_response() -> None:
    """Gecikme kuralı yanıtı bekletir, durum kodu ve gövdeyi korur."""
    addon = _chaos_addon({"type": "delay", "ms": 60})
    started = time.monotonic()
    flow = _play_chaos(addon, _http_flow(), http.Response.make(200, b"gecikmeli"))
    elapsed = time.monotonic() - started
    assert elapsed >= 0.03
    assert flow.response is not None
    assert flow.response.status_code == 200
    assert flow.response.content == b"gecikmeli"
    assert flow.metadata[CHAOS_KEY]["effect"] == "delay"


def test_chaos_skips_streamed_websocket_and_preanswered_flows() -> None:
    """Akıtılan yanıtlar, WebSocket akışları ve önceden yanıtlı istekler bozulmaz."""
    addon = _chaos_addon({"type": "status", "code": 500, "body": "bozuk"})

    # 1. Akıtılan (stream) yanıt
    streamed_resp = http.Response.make(200, b"video")
    streamed_resp.stream = True
    streamed = _play_chaos(addon, _http_flow(), streamed_resp)
    assert streamed.response is not None
    assert streamed.response.status_code == 200
    assert CHAOS_KEY not in streamed.metadata

    # 2. WebSocket yükseltmesi
    ws_flow = _http_flow(host="api.test", path="/ws")
    addon.request(ws_flow)
    ws_flow.response = http.Response.make(101, b"")
    ws_flow.websocket = websocket.WebSocketData()
    asyncio.run(addon.response(ws_flow))
    assert ws_flow.response is not None
    assert ws_flow.response.status_code == 101
    assert CHAOS_KEY not in ws_flow.metadata

    # 3. İstek aşamasında başka eklentice yanıtlanmış akış
    preanswered = _http_flow(status=200, resp_body=b"hazir")
    addon.request(preanswered)
    asyncio.run(addon.response(preanswered))
    assert preanswered.response is not None
    assert preanswered.response.status_code == 200
    assert preanswered.response.content == b"hazir"
    assert CHAOS_KEY not in preanswered.metadata


def test_chaos_pin_disrupts_only_pinned_template_endpoint() -> None:
    """ChaosPin yalnız sabitlenen yol şablonunu aynı kural ve alanla bozar."""
    pin = ChaosPin(
        method="GET",
        host="api.test",
        path_template="/notes/{id}",
        rule_id="t.r0",
        field="title",
    )
    addon = _chaos_addon({"type": "json_mutation", "op": "null_field"}, pin=pin)
    payload = b'{"id": 42, "title": "merhaba"}'
    headers = {"content-type": "application/json"}

    for path in ("/notes/42?lang=tr", "/notes/99"):
        flow = _play_chaos(addon, _http_flow(path=path), http.Response.make(200, payload, headers))
        assert flow.response is not None
        assert flow.response.content is not None
        assert json.loads(flow.response.content) == {"id": 42, "title": None}
        assert flow.metadata[CHAOS_KEY]["field"] == "title"

    other = _play_chaos(addon, _http_flow(path="/users/42"), http.Response.make(200, payload, headers))
    assert other.response is not None
    assert other.response.content is not None
    assert json.loads(other.response.content) == {"id": 42, "title": "merhaba"}
    assert CHAOS_KEY not in other.metadata


@pytest.mark.parametrize(
    ("content", "problem"),
    [
        (None, "okunamadı"),
        (
            "version: 2\nrules: [{id: a.b, match: {probability: 1}, effect: {type: kill_connection}}]\n",
            "version",
        ),
        (
            "version: 1\nrules: [{id: gecersiz, match: {probability: 1}, effect: {type: kill_connection}}]\n",
            "id",
        ),
        (
            "version: 1\nextra_key: 1\n"
            "rules: [{id: a.b, match: {probability: 1}, effect: {type: kill_connection}}]\n",
            "extra_key",
        ),
        (
            "version: 1\nrules:\n"
            "  - {id: a.b, match: {probability: 1}, effect: {type: truncate_body, keep_ratio: 1.0}}\n",
            "keep_ratio",
        ),
        ("", "geçersiz"),
        ("- liste\n- girdi\n", "geçersiz"),
    ],
)
def test_load_chaos_rules_rejects_corrupt_and_missing_files(
    tmp_path: Path, content: str | None, problem: str
) -> None:
    """Eksik, boş ya da şemaya aykırı kaos kural dosyaları ConfigError yükseltir."""
    path = tmp_path / "chaos.yaml"
    if content is not None:
        path.write_text(content, encoding="utf-8")
    with pytest.raises(ConfigError, match=problem):
        load_chaos_rules(path)


# ---------------------------------------------------------------- ReplayAddon
def test_replay_serves_recorded_response_with_clean_headers_and_multi_cookies(tmp_path: Path) -> None:
    """Kayıtla eşleşen istek çözülmüş gövde, temiz başlıklar ve çoklu çerezle yanıtlanır."""
    original_body = b'{"created": true}'
    compressed = gzip.compress(original_body)
    recorded = _http_flow(
        method="POST",
        path="/notes",
        req_body=b'{"title":"a"}',
        status=201,
        resp_body=b"",
        resp_headers=[
            ("content-type", "application/json"),
            ("connection", "keep-alive"),
            ("x-custom", "deger"),
            ("set-cookie", "a=1; Path=/"),
            ("set-cookie", "b=2; HttpOnly"),
        ],
    )
    assert recorded.response is not None
    recorded.response.headers["content-encoding"] = "gzip"
    recorded.response.raw_content = compressed
    recorded.response.headers["content-length"] = str(len(compressed))
    mitm_path = _write_mitm(tmp_path / "flows.mitm", recorded)

    addon = ReplayAddon(load_recording(mitm_path, "template"), "502")
    incoming = _http_flow(method="POST", path="/notes", req_body=b'{"title":"a"}')
    addon.request(incoming)

    assert incoming.response is not None
    assert incoming.response.status_code == 201
    assert incoming.response.content == original_body
    assert incoming.response.headers.get("content-encoding") is None
    assert incoming.response.headers.get("connection") is None
    assert incoming.response.headers["x-custom"] == "deger"
    assert incoming.response.headers.get_all("set-cookie") == ["a=1; Path=/", "b=2; HttpOnly"]
    assert incoming.metadata[MOCK_KEY] == "recording"


@pytest.mark.parametrize(
    ("on_missing", "expected_status"),
    [("502", 502), ("404", 404), ("passthrough", None)],
)
def test_replay_unmatched_request_respects_on_missing_policy(
    tmp_path: Path, on_missing: MockMissing, expected_status: int | None
) -> None:
    """Kayıtta bulunmayan istek on_missing ayarına göre yanıtlanır ya da sunucuya geçer."""
    mitm_path = _write_mitm(tmp_path / "flows.mitm", _http_flow(path="/notes", status=200, resp_body=b"ok"))
    addon = ReplayAddon(load_recording(mitm_path, "template"), on_missing)

    unmatched = _http_flow(path="/bilinmeyen")
    addon.request(unmatched)

    if expected_status is None:
        assert unmatched.response is None
        assert MOCK_KEY not in unmatched.metadata
    else:
        assert unmatched.response is not None
        assert unmatched.response.status_code == expected_status
        assert unmatched.response.content == b""
        assert unmatched.response.headers["content-type"] == "text/plain"
        assert unmatched.metadata[MOCK_KEY] == "missing"


@pytest.mark.parametrize(
    "host",
    [
        "connectivitycheck.gstatic.com",
        "play.googleapis.com",
        "android.com",
        "aegis-proxy.invalid",
    ],
)
def test_replay_never_intercepts_system_tool_or_preanswered_flows(tmp_path: Path, host: str) -> None:
    """Sistem servisleri, araç adresleri ve önceden yanıtlı akışlar kayıttan yanıtlanmaz."""
    mitm_path = _write_mitm(
        tmp_path / "flows.mitm",
        _http_flow(host="api.test", path="/ok", status=200, resp_body=b"ok"),
        _http_flow(host="connectivitycheck.gstatic.com", path="/generate_204", status=200, resp_body=b"x"),
    )
    addon = ReplayAddon(load_recording(mitm_path, "template"), "502")

    skipped = _http_flow(host=host, path="/generate_204")
    addon.request(skipped)
    assert skipped.response is None
    assert MOCK_KEY not in skipped.metadata

    preanswered = _http_flow(host="api.test", path="/ok", status=202, resp_body=b"hazir")
    addon.request(preanswered)
    assert preanswered.response is not None
    assert preanswered.response.status_code == 202
    assert preanswered.response.content == b"hazir"
    assert MOCK_KEY not in preanswered.metadata


def test_replay_restores_original_response_from_chaos_corrupted_recording(tmp_path: Path) -> None:
    """Kaosun bozduğu ya da kopardığı akışlar oynatılırken sunucunun özgün yanıtı verilir."""
    status_chaos = _chaos_addon({"type": "status", "code": 500, "body": '{"error":"chaos"}'})
    kill_chaos = _chaos_addon({"type": "kill_connection"})

    broken_status = _play_chaos(
        status_chaos,
        _http_flow(path="/items"),
        http.Response.make(200, b'{"items":[1]}', {"content-type": "application/json", "x-srv": "a"}),
    )
    killed_flow = _play_chaos(
        kill_chaos,
        _http_flow(path="/profile"),
        http.Response.make(200, b'{"user":"ali"}', {"content-type": "application/json", "x-srv": "b"}),
    )
    mitm_path = _write_mitm(tmp_path / "flows.mitm", broken_status, killed_flow)

    addon = ReplayAddon(load_recording(mitm_path, "body"), "502")

    items_req = _http_flow(path="/items")
    addon.request(items_req)
    assert items_req.response is not None
    assert items_req.response.status_code == 200
    assert items_req.response.content == b'{"items":[1]}'
    assert items_req.response.headers["x-srv"] == "a"
    assert items_req.metadata[MOCK_KEY] == "recording"

    profile_req = _http_flow(path="/profile")
    addon.request(profile_req)
    assert profile_req.response is not None
    assert profile_req.response.status_code == 200
    assert profile_req.response.content == b'{"user":"ali"}'
    assert profile_req.response.headers["x-srv"] == "b"
    assert profile_req.metadata[MOCK_KEY] == "recording"


def test_recording_parts_and_load_recording_follow_oldest_to_newest_order(tmp_path: Path) -> None:
    """Bölünmüş kayıt parçaları sayısal sırayla en eskiden en yeniye yüklenir."""
    main_path = tmp_path / "flows.mitm"
    part_1 = tmp_path / "flows.1.mitm"
    part_2 = tmp_path / "flows.2.mitm"
    part_10 = tmp_path / "flows.10.mitm"

    _write_mitm(part_10, _http_flow(path="/feed", status=200, resp_body=b"v1"))
    _write_mitm(part_2, _http_flow(path="/feed", status=200, resp_body=b"v2"))
    _write_mitm(part_1, _http_flow(path="/feed", status=200, resp_body=b"v3"))
    _write_mitm(main_path, _http_flow(path="/feed", status=200, resp_body=b"v4"))
    # İlgisiz dosyalar yok sayılmalı
    (tmp_path / "other.1.mitm").write_bytes(b"alakasiz")
    (tmp_path / "flows.bak.mitm").write_bytes(b"alakasiz")
    (tmp_path / "flows.jsonl").write_text("{}\n", encoding="utf-8")

    assert recording_parts(main_path) == [part_10, part_2, part_1, main_path]

    addon = ReplayAddon(load_recording(main_path, "body"), "502")
    bodies: list[bytes] = []
    for _ in range(5):
        req = _http_flow(path="/feed")
        addon.request(req)
        assert req.response is not None
        bodies.append(req.response.content or b"")
    assert bodies == [b"v1", b"v2", b"v3", b"v4", b"v4"]


def test_load_recording_skips_unusable_flows_and_tolerates_truncated_tail(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """Sonu kesilmiş kayıtta önceki geçerli akışlar okunur; kullanılamaz akışlar elenir."""
    valid = _http_flow(path="/ok", status=200, resp_body=b"tamam")
    tool_flow = _http_flow(host="aegis-proxy.invalid", path="/health", status=200, resp_body=b"tok")
    missing_mock = _http_flow(path="/once-missing", status=502, resp_body=b"")
    missing_mock.metadata[MOCK_KEY] = "missing"
    no_response = _http_flow(path="/no-resp")
    streamed = _http_flow(path="/big", status=200, resp_body=b"x")
    assert streamed.response is not None
    streamed.response.raw_content = None
    tcp_flow = tflow.ttcpflow()

    mitm_path = _write_mitm(
        tmp_path / "flows.mitm",
        valid,
        tool_flow,
        missing_mock,
        no_response,
        streamed,
        tcp_flow,
    )
    with mitm_path.open("ab") as fh:
        fh.write(b"9999:yarim-kalmis-akis")

    with caplog.at_level(logging.WARNING, logger="aegis.network.addon_replay"):
        recording = load_recording(mitm_path, "body")

    assert recording.count == 1
    assert any("okunamadı" in rec.message for rec in caplog.records)

    addon = ReplayAddon(recording, "404")
    ok_req = _http_flow(path="/ok")
    addon.request(ok_req)
    assert ok_req.response is not None
    assert ok_req.response.status_code == 200
    assert ok_req.response.content == b"tamam"

    for skipped_path in ("/once-missing", "/no-resp", "/big"):
        req = _http_flow(path=skipped_path)
        addon.request(req)
        assert req.response is not None
        assert req.response.status_code == 404
        assert req.metadata[MOCK_KEY] == "missing"


def test_load_recording_rejects_corrupt_empty_unusable_or_missing_files(tmp_path: Path) -> None:
    """Boş, bozuk, oynatılacak yanıtı olmayan ya da bulunmayan kayıt dosyası hata verir."""
    empty_path = tmp_path / "empty.mitm"
    empty_path.write_bytes(b"")
    with pytest.raises(ValueError, match="oynatılacak yanıt yok"):
        load_recording(empty_path, "template")

    corrupt_path = tmp_path / "corrupt.mitm"
    corrupt_path.write_bytes(b"bu bir flows.mitm dosyasi degil\x00\xff")
    with pytest.raises(ValueError, match="oynatılacak yanıt yok"):
        load_recording(corrupt_path, "template")

    unusable_path = _write_mitm(
        tmp_path / "unusable.mitm",
        tflow.ttcpflow(),
        _http_flow(path="/no-resp"),
        _http_flow(host="aegis-proxy.invalid", path="/health", status=200, resp_body=b"tok"),
    )
    with pytest.raises(ValueError, match="oynatılacak yanıt yok"):
        load_recording(unusable_path, "template")

    with pytest.raises(FileNotFoundError):
        load_recording(tmp_path / "yok.mitm", "template")
