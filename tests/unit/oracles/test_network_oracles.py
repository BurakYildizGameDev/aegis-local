"""A13.3: NET-CLEAR, NET-DUP, NET-5XX, NET-REFL, PRIV-3P (ADR 0030). Akışlar gerçek `build_record` ile
kurulur: oracle'lar proxy sürecinin ürettiği maskeli özetin aynısını görür."""

from __future__ import annotations

import json
from typing import Any

import pytest

from aegis.core.events import RunEvent
from aegis.core.findings import Confidence
from aegis.core.models import Action, ActionType
from aegis.core.network import FlowSummary, is_local_host
from aegis.core.redaction import redaction_token
from aegis.engine.canary import CanaryFactory, CanaryRegistry
from aegis.network.flow_model import RawFlow, RawMessage, build_record
from aegis.network.masking import FlowMasker
from aegis.oracles.network.cleartext import CleartextOracle
from aegis.oracles.network.duplicate_request import DuplicateRequestOracle
from aegis.oracles.network.reflection import ReflectionOracle
from aegis.oracles.network.server_error import ServerErrorOracle
from aegis.oracles.network.third_party import ThirdPartyLeakOracle

from .test_a7_oracles import RegCtx

pytest.importorskip("genson")  # `build_record` gövde şemasını da çıkarır

JSON = ("content-type", "application/json")
HTML = ("content-type", "text/html; charset=utf-8")


@pytest.fixture
def registry() -> CanaryRegistry:
    return CanaryRegistry(CanaryFactory("abcdef"))


def flow(
    method: str = "GET",
    target: str = "/",
    *,
    scheme: str = "http",
    host: str = "api.test",
    n: int = 1,
    ts: float = 1.0,
    status: int | None = 200,
    body: Any = None,
    headers: tuple[tuple[str, str], ...] = (),
    answer: str = "",
    answer_type: tuple[str, str] = JSON,
    answer_headers: tuple[tuple[str, str], ...] = (),
    secrets: tuple[str, ...] = (),
) -> FlowSummary:
    masker = FlowMasker()
    masker.watch(secrets)
    content = b"" if body is None else json.dumps(body, ensure_ascii=False).encode()
    return build_record(
        RawFlow(
            flow_id=f"N{n:06d}",
            raw_id="r",
            ts_request=ts,
            scheme=scheme,
            host=host,
            port=443 if scheme == "https" else 80,
            method=method,
            target=target,
            request=RawMessage((*((JSON,) if content else ()), *headers), content),
            status=status,
            response=RawMessage((answer_type, *answer_headers), answer.encode()),
        ),
        masker,
    ).summary()


def event(
    summary: FlowSummary, *, owner: str = "app", certain: bool = True, tap: str | None = None
) -> RunEvent:
    data: dict[str, Any] = {"flow": summary.model_dump(mode="json"), "owner": owner, "certain": certain}
    if tap:
        data["rapid_tap_action"] = tap
    return RunEvent(seq=7, ts=2.0, kind="network_flow", data=data)


def typed(payload: str, payload_id: str | None) -> Action:
    return Action(
        action_id="A1", type=ActionType.INPUT_TEXT, payload=payload, payload_id=payload_id, origin="fuzzer"
    )


# ---------------------------------------------------------------- NET-CLEAR
@pytest.mark.parametrize(
    ("summary", "field"),
    [
        (flow("POST", "/login", body={"email": "a@b.c", "password": "Aegis-2026"}), "password"),
        (flow(headers=(("Authorization", "Bearer abcdef123456"),)), "authorization"),
        (flow(headers=(("Cookie", "theme=dark; JSESSIONID=ab12cd34ef"),)), "JSESSIONID"),
        (flow(target="/x?access_token=abcdef123456"), "access_token"),
        (flow(answer='{"access_token": "abcdef123456"}'), "access_token"),
    ],
)
def test_credentials_over_http(registry: CanaryRegistry, summary: FlowSummary, field: str) -> None:
    [found] = CleartextOracle().on_event(RegCtx(registry), event(summary))
    assert found.rule_id == "NET-CLEAR-002"
    assert found.extra["fields"] == [field]
    assert found.confidence is Confidence.CONFIRMED
    for secret in ("Aegis-2026", "abcdef123456", "ab12cd34ef"):
        assert secret not in found.model_dump_json()


def test_credentials_over_http_count_even_on_localhost(registry: CanaryRegistry) -> None:
    """T09: yerel backend'e giden giriş isteği."""
    summary = flow("POST", "/login", host="127.0.0.1", body={"password": "x-9999"})
    [found] = CleartextOracle().on_event(RegCtx(registry), event(summary))
    assert found.rule_id == "NET-CLEAR-002"
    assert "yerel bir geliştirme sunucusu" in found.description


def test_password_canary_in_unknown_field(registry: CanaryRegistry) -> None:
    password, text = registry.issue("password"), registry.issue("free_text")
    oracle = CleartextOracle()
    [found] = oracle.on_event(RegCtx(registry), event(flow("POST", "/x", body={"p1": password})))
    assert (found.rule_id, found.extra["fields"]) == ("NET-CLEAR-002", ["p1"])
    [plain] = oracle.on_event(RegCtx(registry), event(flow("POST", "/x", body={"p1": text})))
    assert plain.rule_id == "NET-CLEAR-001"


def test_plain_http_rules(registry: CanaryRegistry) -> None:
    oracle, ctx = CleartextOracle(), RegCtx(registry)
    [first] = oracle.on_event(ctx, event(flow(target="/a"), certain=False))
    [second] = oracle.on_event(ctx, event(flow(target="/b")))
    assert first.rule_id == "NET-CLEAR-001"
    assert first.fingerprint_key == second.fingerprint_key  # adres başına tek bulgu
    assert (first.confidence, second.confidence) == (Confidence.LIKELY, Confidence.CONFIRMED)
    for quiet in (
        event(flow(host="127.0.0.1")),
        event(flow(host="aegis")),  # A17: keşfin adres çubuğuna yazdığı sözcük; noktasız ad internette yok
        event(flow(scheme="https", headers=(("Authorization", "Bearer abcdef123456"),))),
        event(flow(), owner="foreign_app"),
    ):
        assert oracle.on_event(ctx, quiet) == []
    # kimlik sayılmayanlar: CSRF belirteci, sıradan çerez, boş parola alanı
    for summary in (
        flow("POST", "/f", host="10.0.2.2", body={"csrf_token": "abcdef123456", "password": ""}),
        flow(host="10.0.2.2", headers=(("Cookie", "theme=dark; consent=yes"),)),
    ):
        assert oracle.on_event(ctx, event(summary)) == []


# ---------------------------------------------------------------- NET-DUP
def note(n: int, ts: float = 1.0, **kw: Any) -> FlowSummary:
    return flow(
        "POST", "/notes", n=n, ts=ts, status=kw.pop("status", 201), body={"title": kw.pop("t", "a")}, **kw
    )


def duplicates(registry: CanaryRegistry, *events: RunEvent) -> list[Any]:
    oracle = DuplicateRequestOracle()
    return [c for e in events for c in oracle.on_event(RegCtx(registry), e)]


def test_duplicate_post_in_one_rapid_tap(registry: CanaryRegistry) -> None:
    found = duplicates(registry, *(event(note(n, 1 + n / 10), tap="A5") for n in (1, 2, 3, 4)))
    assert len(found) == 1  # dört istek, tek görülme
    assert found[0].rule_id == "NET-DUP-001"
    assert found[0].extra["flow_ids"] == ["N000001", "N000002"]
    assert "100 ms" in found[0].description
    again = duplicates(
        registry, *(event(note(n), tap=tap) for n, tap in ((1, "A5"), (2, "A5"), (3, "A9"), (4, "A9")))
    )
    assert len(again) == 2  # ikinci hızlı dokunmada yine oldu: aynı bulgunun ikinci görülmesi
    assert again[0].fingerprint_key == again[1].fingerprint_key


@pytest.mark.parametrize(
    "pair",
    [
        (event(note(1), tap="A5"), event(note(2), tap="A6")),  # ayrı hızlı dokunmalar
        (event(note(1)), event(note(2))),  # hızlı dokunma yok
        (event(note(1), tap="A5"), event(note(2, t="b"), tap="A5")),  # içerik farklı
        (event(note(1, status=500), tap="A5"), event(note(2), tap="A5")),  # yeniden deneme
        (event(note(1, status=None), tap="A5"), event(note(2), tap="A5")),
        (event(flow(target="/n", n=1), tap="A5"), event(flow(target="/n", n=2), tap="A5")),  # GET
        (
            event(flow("DELETE", "/n?id=1", n=1), tap="A5"),
            event(flow("DELETE", "/n?id=2", n=2), tap="A5"),
        ),
        (
            event(note(1, headers=(("Idempotency-Key", "k"),)), tap="A5"),
            event(note(2, headers=(("Idempotency-Key", "k"),)), tap="A5"),
        ),
        (event(note(1), tap="A5"), event(note(1), tap="A5")),  # aynı akış iki kez
    ],
)
def test_not_duplicates(registry: CanaryRegistry, pair: tuple[RunEvent, RunEvent]) -> None:
    assert duplicates(registry, *pair) == []


# ---------------------------------------------------------------- NET-5XX
@pytest.mark.parametrize(
    ("answer", "label"),
    [
        ('{"error": "sqlite3.OperationalError: unrecognized token"}', "SQL hatası"),
        ("You have an error in your SQL syntax near", "SQL hatası"),
        ("ORA-00933: SQL command not properly ended", "SQL hatası"),
        ("Traceback (most recent call last):\n  File", "stack trace"),
        ("java.lang.NullPointerException\n\tat com.x.Api.get(Api.java:42)", "stack trace"),
        ("at Object.<anonymous> (/srv/app/index.js:10:5)", "stack trace"),
        ("at Shop.Api.Get() in C:\\\\src\\\\Api.cs:line 12", "stack trace"),
    ],
)
def test_error_details_leak(registry: CanaryRegistry, answer: str, label: str) -> None:
    [found] = ServerErrorOracle().on_event(RegCtx(registry), event(flow(status=500, answer=answer)))
    assert (found.rule_id, found.confidence) == ("NET-5XX-002", Confidence.LIKELY)
    assert label in found.title


def test_server_error_needs_fuzz_input(registry: CanaryRegistry) -> None:
    oracle = ServerErrorOracle()
    broken = event(flow("POST", "/notes", status=500, body={"title": "aegis'\""}, answer="{}"))
    [found] = oracle.on_event(RegCtx(registry, [typed("aegis'\"", "sqli.unbalanced")]), broken)
    assert (found.rule_id, found.extra["payload_id"]) == ("NET-5XX-001", "sqli.unbalanced")
    for actions in (
        [],
        [typed("başka", "unicode.mix")],
        [typed("aegis'\"", None)],
        [typed("aegis'\"", "valid.text")],
    ):
        assert oracle.on_event(RegCtx(registry, actions), broken) == []
    for status in (200, 404, 502, 503, None):
        quiet = flow("POST", "/notes", status=status, body={"title": "aegis'\""})
        assert oracle.on_event(RegCtx(registry, [typed("aegis'\"", "sqli.unbalanced")]), event(quiet)) == []


def test_fuzz_input_is_found_in_query_masked_and_truncated_bodies(registry: CanaryRegistry) -> None:
    oracle, long = ServerErrorOracle(), "A" * 10_000
    cases = [
        (flow(target="/search?q=%27", status=500), typed("'", "sqli.quote")),
        (
            flow("POST", "/p", status=500, body={"password": "Gizli-123456"}),
            typed("Gizli-123456", "canary.password"),
        ),
        (flow("POST", "/p", status=500, body={"title": long}), typed(long, "len.10000")),
    ]
    for summary, action in cases:
        [found] = oracle.on_event(RegCtx(registry, [action]), event(summary))
        assert found.extra["payload_id"] == action.payload_id
        assert "Gizli-123456" not in found.model_dump_json()


# ---------------------------------------------------------------- NET-REFL
XSS = "<img src=x onerror=alert(1)>"


def test_reflection_only_in_html_and_unencoded(registry: CanaryRegistry) -> None:
    oracle, ctx = ReflectionOracle(), RegCtx(registry)
    target = "/ara?q=%3Cimg%20src%3Dx%20onerror%3Dalert(1)%3E"
    page = "<html>" + "x" * 9000 + f"<b>{XSS}</b></html>"  # 4 KB'lık kesitin dışında
    [found] = oracle.on_event(ctx, event(flow(target=target, answer=page, answer_type=HTML)))
    assert (found.rule_id, found.extra["field"]) == ("NET-REFL-001", "q")
    posted = flow("POST", "/ara", body={"q": XSS}, answer=page, answer_type=HTML)
    assert len(oracle.on_event(ctx, event(posted))) == 1
    encoded = page.replace(XSS, XSS.replace("<", "&lt;"))
    for quiet in (
        flow(target=target, answer=encoded, answer_type=HTML),
        flow(target=target, answer=json.dumps({"q": XSS})),  # JSON API: normal
        flow(target="/ara?q=html", answer=page, answer_type=HTML),
    ):
        assert oracle.on_event(ctx, event(quiet)) == []


def test_reflected_secret_stays_masked() -> None:
    summary = flow(target="/r?password=%3CGizli-1%3E", answer="<p><Gizli-1></p>", answer_type=HTML)
    assert summary.reflections[0].value == redaction_token("<Gizli-1>")


# ---------------------------------------------------------------- PRIV-3P
def test_user_input_to_tracker(registry: CanaryRegistry) -> None:
    email = registry.issue("email", "valid_value")
    body = {"event": "signup", "props": {"email": f"aegis+{email}@example.com"}}
    ctx, oracle = RegCtx(registry), ThirdPartyLeakOracle()
    sent = flow("POST", "/track", scheme="https", host="api.mixpanel.com", body=body)
    [found] = oracle.on_event(ctx, event(sent))
    assert (found.rule_id, found.extra["kind"], found.extra["field"]) == ("PRIV-3P-001", "email", "email")
    for host in ("api.test", "127.0.0.1", "notmixpanel.com"):
        assert oracle.on_event(ctx, event(flow("POST", "/track", host=host, body=body))) == []
    echoed = flow(scheme="https", host="api.mixpanel.com", answer=json.dumps(body))
    assert oracle.on_event(ctx, event(echoed)) == []  # yalnızca yanıtta: uygulama göndermedi


def test_scope_decides_third_party(registry: CanaryRegistry) -> None:
    secret = "Aegis-2026"
    registry.watch_secret(secret, "password")
    ctx, oracle = RegCtx(registry), ThirdPartyLeakOracle(["*.ornek.test", "127.0.0.1:8000"])
    body = {"password": secret}
    own = flow("POST", "/login", scheme="https", host="api.ornek.test", body=body, secrets=(secret,))
    assert oracle.on_event(ctx, event(own)) == []
    other = flow("POST", "/l", scheme="https", host="cdn.test", body=body, secrets=(secret,))
    [found] = oracle.on_event(ctx, event(other))
    assert found.extra["kind"] == "password"
    assert secret not in found.model_dump_json()


def test_local_host_names() -> None:
    for host in ("localhost", "aegis", "nas.", "10.0.2.2", "192.168.1.5"):
        assert is_local_host(host), host
    for host in ("example.com", "8.8.8.8", "", "2001:4860::8888"):
        assert not is_local_host(host), host
