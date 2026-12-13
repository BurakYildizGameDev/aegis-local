"""Akış kaydı, yol şablonlama, uç nokta haritası, şema birleştirme, OpenAPI, oturum deposu (A13.1)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from aegis.core.network import FlowSummary
from aegis.core.redaction import redaction_token
from aegis.network.endpoint_map import build_endpoint_map, resolve_templates, template_path
from aegis.network.flow_model import FlowRecord, RawFlow, RawMessage, build_record, read_records
from aegis.network.masking import FlowMasker
from aegis.network.outputs import write_network_outputs
from aegis.network.schema_infer import MAX_SCHEMA_CHARS, build_openapi, infer_body_schema, infer_schema
from aegis.network.session_store import SessionStore, extract_credentials

pytest.importorskip("genson")

JSON = (("content-type", "application/json; charset=utf-8"),)
TOKEN = "tok_5f9a8b7c6d5e4f3a2b1c"


def raw(
    target: str = "/",
    method: str = "GET",
    *,
    n: int = 1,
    host: str = "api.test",
    status: int | None = 200,
    request: Any = None,
    response: Any = None,
    headers: tuple[tuple[str, str], ...] = (),
    resp_headers: tuple[tuple[str, str], ...] = (),
    **kw: Any,
) -> RawFlow:
    def message(data: Any, extra: tuple[tuple[str, str], ...]) -> RawMessage:
        if data is None:
            return RawMessage(extra)
        return RawMessage((*JSON, *extra), json.dumps(data).encode())

    return RawFlow(
        flow_id=f"N{n:06d}",
        raw_id=f"raw-{n}",
        ts_request=float(n),
        scheme=kw.pop("scheme", "http"),
        host=host,
        port=kw.pop("port", 80),
        method=method,
        target=target,
        request=message(request, headers),
        ts_response=n + 0.1 if status else None,
        status=status,
        response=message(response, resp_headers),
        **kw,
    )


def records(*flows: RawFlow) -> list[FlowRecord]:
    masker = FlowMasker()
    return [build_record(f, masker) for f in flows]


# ---------------------------------------------------------------- yol şablonlama
@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("/", "/"),
        ("", "/"),
        ("/notes/42", "/notes/{id}"),
        ("/notes/-1/", "/notes/{id}/"),
        ("/u/6f1e2c1a-1b2c-4d5e-8f90-aabbccddeeff", "/u/{uuid}"),
        ("/c/0123456789abcdef", "/c/{hex}"),
        ("/d/2026-12-13", "/d/{date}"),
        ("/a/ali%40ornek.com", "/a/{email}"),
        ("/r/dGhpcyBpcyBhIHRva2Vu9x", "/r/{token}"),
        ("/j/eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.c2ln", "/j/{token}"),
        ("/s/AGC-7f3a91-0042-x9", "/s/{token}"),
        ("/f/123.json", "/f/{id}.json"),
        ("/x/" + "z" * 500, "/x/{var}"),
        # değişken OLMAYANLAR
        ("/v1/login", "/v1/login"),
        ("/api/v2/users", "/api/v2/users"),
        ("/notification-preferences-v2", "/notification-preferences-v2"),
        ("/getUserNotificationSettings2", "/getUserNotificationSettings2"),
        ("/static/app.js", "/static/app.js"),
    ],
)
def test_template_path(path: str, expected: str) -> None:
    assert template_path(path) == expected


def test_five_values_with_same_shape_merge() -> None:
    user = {"name": "x", "email": "y"}
    flows = [raw(f"/users/{name}", n=i, response=user) for i, name in enumerate(["a", "b", "c", "d", "e"])]
    assert resolve_templates(records(*flows)) == ["/users/{var}"] * 5
    assert resolve_templates(records(*flows[:4])) == ["/users/a", "/users/b", "/users/c", "/users/d"]


def test_distinct_endpoints_do_not_merge() -> None:
    """Beşten çok farklı uç nokta tek `/{var}` olmamalı (TDD kuralının düz uygulaması olurdu)."""
    flows = [
        raw(f"/{name}", n=i, response={key: 1, "total": 2})
        for i, (name, key) in enumerate(
            [("notes", "items"), ("me", "email"), ("feed", "posts"), ("tags", "tags"), ("stats", "users")]
        )
    ]
    flows += [
        raw(f"/cart/{verb}", "POST", n=10 + i, response={"ok": True}) for i, verb in enumerate("abcdef")
    ]
    templates = resolve_templates(records(*flows))
    assert len(set(templates)) == 11
    assert not any("{var}" in t for t in templates)


def test_errors_do_not_trigger_merge() -> None:
    flows = [
        raw(f"/x/{c}", n=i, status=404, response={"detail": "yok", "code": 1}) for i, c in enumerate("abcdef")
    ]
    assert len(set(resolve_templates(records(*flows)))) == 6


def test_merge_in_middle_segment_and_files() -> None:
    posts = [{"id": 1, "title": "t"}]
    middle = [raw(f"/u/{c}/posts", n=i, response=posts) for i, c in enumerate("abcde")]
    assert set(resolve_templates(records(*middle))) == {"/u/{var}/posts"}
    png = (("content-type", "image/png"),)
    images = [raw(f"/img/{c}.png", n=i, resp_headers=png) for i, c in enumerate("abcde")]
    assert set(resolve_templates(records(*images))) == {"/img/{var}"}
    root = [raw(f"/{c}.png", n=i, resp_headers=png) for i, c in enumerate("abcde")]
    assert len(set(resolve_templates(records(*root)))) == 5


# ---------------------------------------------------------------- kayıt
def test_build_record_masks_and_summarizes() -> None:
    flow = raw(
        f"/login?next=/home&token={TOKEN}",
        "post",
        host="API.Test",
        request={"email": "a@b.c", "password": "Aegis-2026"},
        response={"access_token": TOKEN},
        headers=(("Authorization", f"Bearer {TOKEN}"),),
    )
    record = records(flow)[0]
    assert (record.method, record.host, record.path, record.path_template) == (
        "POST",
        "api.test",
        "/login",
        "/login",
    )
    assert record.query_keys == ("next", "token")
    assert record.status == 200
    assert record.ts_response == 1.1
    assert record.content_type == "application/json"
    dumped = record.model_dump_json()
    assert TOKEN not in dumped
    assert "Aegis-2026" not in dumped
    assert record.req_schema == {
        "type": "object",
        "properties": {"email": {"type": "string"}, "password": {"type": "string"}},
        "required": ["email", "password"],
    }
    summary = record.summary()
    assert type(summary) is FlowSummary
    assert "req_schema" not in summary.model_dump()


def test_streamed_body_keeps_size_only() -> None:
    flow = raw("/video")
    streamed = RawMessage((("content-type", "video/mp4"),), None, 9_000_000)
    record = build_record(
        RawFlow(**{**{k: getattr(flow, k) for k in flow.__dataclass_fields__}, "response": streamed}),
        FlowMasker(),
    )
    assert record.resp_body_size == 9_000_000
    assert record.resp_body_sha256 is None
    assert record.resp_body_excerpt is None


def test_absolute_form_target() -> None:
    assert records(raw("http://api.test/a/1?x=1"))[0].path_template == "/a/{id}"


def test_read_records_skips_partial_last_line(tmp_path: Path) -> None:
    path = tmp_path / "flows.jsonl"
    lines = [r.model_dump_json(exclude_defaults=True) for r in records(raw("/a", n=1), raw("/b", n=2))]
    path.write_text(lines[0] + "\n\n" + lines[1][:40], encoding="utf-8")
    assert [r.path for r in read_records(path)] == ["/a"]
    path.write_text(lines[0][:40] + "\n" + lines[1] + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="1: bozuk akış"):
        list(read_records(path))
    assert list(read_records(tmp_path / "yok.jsonl")) == []


# ---------------------------------------------------------------- harita + OpenAPI
def sample() -> list[FlowRecord]:
    auth = (("Authorization", f"Bearer {TOKEN}"),)
    return records(
        raw("/notes", n=1, response={"items": [], "total": 0}, headers=auth),
        raw("/notes?page=2", n=2, response={"items": [{"id": 1}], "next": "x"}),
        raw("/notes", "POST", n=3, status=201, request={"title": "a"}, response={"id": 1}),
        raw("/notes", "POST", n=4, status=201, request={"title": "a", "body": "b"}, response={"id": 2}),
        raw("/u/1/notes/2", n=5, response={"id": 2}),
        raw("/yok", n=6, status=404, response={"detail": "yok"}),
        raw("/offline", n=7, status=None, error="bağlantı reddedildi"),
        raw("/t", n=8, host="cdn.test", scheme="https", port=443),
    )


def test_endpoint_map() -> None:
    endpoints = build_endpoint_map(sample())
    by_key = {(e.method, e.host, e.path_template): e for e in endpoints.endpoints}
    assert endpoints.flows == 8
    assert endpoints.hosts == {"http://api.test:80": 7, "https://cdn.test:443": 1}
    notes = by_key["GET", "api.test", "/notes"]
    assert notes.calls == 2
    assert notes.statuses == {"200": 2}
    assert notes.query_keys == ("page",)
    assert notes.auth == ("authorization",)
    assert notes.mean_ms == 100.0
    assert notes.first_flow_id == "N000001"
    assert by_key["GET", "api.test", "/offline"].statuses == {"error": 1}
    assert by_key["GET", "api.test", "/u/{id}/notes/{id}"].examples == ("/u/1/notes/2",)


def test_openapi_document() -> None:
    doc = build_openapi(sample(), "Deneme")
    assert doc["openapi"] == "3.1.0"
    assert doc["servers"] == [{"url": "http://api.test"}, {"url": "https://cdn.test"}]
    assert "/yok" not in doc["paths"]  # yalnızca 404: uç nokta değil
    listing = doc["paths"]["/notes"]["get"]
    assert listing["parameters"] == [
        {"name": "page", "in": "query", "required": False, "schema": {"type": "string"}}
    ]
    schema = listing["responses"]["200"]["content"]["application/json"]["schema"]
    assert schema["required"] == ["items"]  # her örnekte bulunan tek alan
    assert set(schema["properties"]) == {"items", "total", "next"}
    body = doc["paths"]["/notes"]["post"]["requestBody"]
    assert body["required"] is True
    assert body["content"]["application/json"]["schema"]["required"] == ["title"]
    nested = doc["paths"]["/u/{id}/notes/{id2}"]
    assert [p["name"] for p in nested["parameters"]] == ["id", "id2"]
    assert doc["paths"]["/offline"]["get"]["responses"] == {"default": {"description": "yanıt alınamadı"}}
    assert doc["paths"]["/t"]["servers"] == [{"url": "https://cdn.test"}]


def test_schema_inference_edges() -> None:
    assert infer_body_schema(b"") is None
    assert infer_body_schema(b"duz metin", "text/plain") is None
    assert infer_body_schema(b'{"a": ', "application/json") is None
    form = infer_body_schema(b"a=1&b=x", "application/x-www-form-urlencoded")
    assert form is not None
    assert form["properties"] == {"a": {"type": "string"}, "b": {"type": "string"}}
    huge = {f"anahtar-{i}": i for i in range(2000)}
    assert infer_schema(huge) == {"type": "object"}
    assert len(json.dumps(huge)) > MAX_SCHEMA_CHARS


def test_write_network_outputs(tmp_path: Path) -> None:
    flows = list(reversed(sample()))  # tamamlanma sırası istek sırasından farklı olabilir
    (tmp_path / "flows.jsonl").write_text(
        "".join(r.model_dump_json(exclude_defaults=True) + "\n" for r in flows), encoding="utf-8"
    )
    store = SessionStore()
    endpoints = write_network_outputs(tmp_path, "Deneme", store)
    assert len(endpoints.endpoints) == 6
    written = json.loads((tmp_path / "endpoint_map.json").read_text(encoding="utf-8"))
    assert written["flows"] == 8
    assert json.loads((tmp_path / "openapi.json").read_text(encoding="utf-8"))["info"]["title"] == "Deneme"
    assert json.loads((tmp_path / "sessions.json").read_text(encoding="utf-8")) == {"credentials": []}


# ---------------------------------------------------------------- oturum deposu
def test_credentials_from_every_source() -> None:
    flow = raw(
        "/login",
        "POST",
        headers=(("Authorization", f"Bearer {TOKEN}"), ("Cookie", "sid=abcdefgh1; lang=tr")),
        resp_headers=(("Set-Cookie", "sid=yeni-deger-2; Path=/; HttpOnly"),),
        response={"data": [{"refreshToken": "r-123456789", "token_type": "bearer"}]},
    )
    found = {(c.source, c.name, c.secret) for c in extract_credentials(flow)}
    assert found == {
        ("request_header", "authorization", TOKEN),
        ("request_cookie", "sid", "abcdefgh1"),
        ("request_cookie", "lang", "tr"),
        ("response_cookie", "sid", "yeni-deger-2"),
        ("response_body", "refreshToken", "r-123456789"),
    }
    assert TOKEN not in repr(extract_credentials(flow))


def test_failed_login_body_is_not_credential() -> None:
    assert extract_credentials(raw("/login", status=401, response={"token": "gecersiz-token"})) == []


def test_session_store() -> None:
    store = SessionStore()
    old = raw("/a", n=1, headers=(("Authorization", "Bearer eski-token-1"),))
    new = raw("/a", n=2, headers=(("Authorization", "Bearer yeni-token-2"), ("Cookie", "lang=tr")))
    assert [store.add(c) for c in extract_credentials(old)] == [True]
    assert [store.add(c) for c in extract_credentials(old)] == [False]
    for credential in extract_credentials(new):
        store.add(credential)
    assert len(store) == 3
    assert store.latest("API.test", 80)["authorization"].value == "Bearer yeni-token-2"
    assert store.latest("baska.test", 80) == {}
    assert store.secret_values() == ("eski-token-1", "yeni-token-2")  # "tr" sır sayılmaz
    masked = store.masked()
    assert masked[0] == {
        "host": "api.test:80",
        "source": "request_header",
        "name": "authorization",
        "value": redaction_token("eski-token-1"),
        "seen": 2,
        "first_flow_id": "N000001",
        "last_flow_id": "N000001",
    }
    assert "eski-token-1" not in json.dumps(masked)
