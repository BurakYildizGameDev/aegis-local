"""Yetkilendirme testi: plan, karşılaştırma, oturumlar, kapsam koruması (A15, ADR 0008)."""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from itertools import pairwise
from pathlib import Path
from typing import Any

import pytest

from aegis.cli.authz import authz_scope, checked_scope
from aegis.core.authz import AuthzCheck, AuthzIdentity, AuthzVerdict
from aegis.core.clock import Clock, FakeClock
from aegis.core.config import AuthzSection, RunConfig
from aegis.core.errors import ConfigError, ScopeViolation
from aegis.core.findings import Confidence
from aegis.core.network import FlowChaos
from aegis.core.scope import ScopeConfig
from aegis.network.authz.comparator import body_canaries, similarity
from aegis.network.authz.planner import AuthzPlan, build_plan
from aegis.network.authz.sessions import UserSessions, identity_headers
from aegis.network.authz.tester import AuthzTester
from aegis.network.flow_model import FlowRecord
from aegis.network.session_store import Credential, SessionStore
from aegis.oracles.network.authz import candidate_for

pytest.importorskip("genson")
pytest.importorskip("httpx")

import httpx

from aegis.network.scope_guard import GuardedHttpClient, RequestLimitReached

from .test_flow_records import raw, records

CANARY = "AGC-7f3a91-0042-x9"
TOKEN_A, TOKEN_B = "tok_aaaaaaaaaaaaaaaa1111", "tok_bbbbbbbbbbbbbbbb2222"
AUTH_A = (("authorization", f"Bearer {TOKEN_A}"),)
API = "http://api.test"


def scope(**tests: Any) -> ScopeConfig:
    allowed = tests.pop("allowed", ["api.test"])
    sessions = tests.pop("sessions", {})
    return ScopeConfig.model_validate(
        {
            "authorization": {"statement": "Sahibiyim.", "owner": "Test", "date": "2026-12-14"},
            "network": {
                "allowed_hosts": allowed,
                "active_tests": {"authz": True, "rate_limit_rps": 1000, **tests},
            },
            "sessions": sessions,
        }
    )


def plan(*flows: Any, **tests: Any) -> AuthzPlan:
    return build_plan(records(*flows), scope(**tests))


def labels(found: AuthzPlan) -> list[str]:
    return [f"{e.method} {e.path_template}" for e in found.endpoints]


# ---------------------------------------------------------------- plan
def test_plan_takes_resources_and_authenticated_reads() -> None:
    found = plan(
        raw("/notes/7", n=1, headers=AUTH_A, response={"id": 7, "title": "x"}),
        raw("/orders?user_id=4", n=2, headers=AUTH_A, response={"total": 3}),
        raw("/admin/stats", n=3, headers=AUTH_A, response={"notes": 5}),
        raw("/health", n=4, response={"status": "ok"}),
    )
    assert [(e.path_template, e.resource) for e in found.endpoints] == [
        ("/notes/{id}", True),
        ("/orders", True),
        ("/admin/stats", False),
    ]
    assert found.skipped == {"public": 1}


@pytest.mark.parametrize(
    ("flow", "reason"),
    [
        (raw("/notes/1", host="baska.test", headers=AUTH_A), "out_of_scope"),
        (raw("/notes/1", status=404, headers=AUTH_A), "failed"),
        (raw("/notes", "POST", headers=AUTH_A, request={"title": "x"}), "method"),
        (raw("/logout", headers=AUTH_A), "side_effect"),
        (raw("/notes/1?token=gizli-deger-12", headers=AUTH_A), "masked"),
        (raw("/a/1.png", headers=AUTH_A, resp_headers=(("content-type", "image/png"),)), "asset"),
    ],
)
def test_plan_skips(flow: Any, reason: str) -> None:
    found = plan(flow)
    assert found.endpoints == ()
    assert found.skipped == {reason: 1}


def test_mutating_methods_need_explicit_permission() -> None:
    flows = [
        raw("/notes/1", "PUT", n=1, headers=AUTH_A, request={"title": "x"}, response={"id": 1}),
        raw("/notes/1", "DELETE", n=2, headers=AUTH_A),
        raw("/notes", "POST", n=3, headers=AUTH_A, request={"note_id": 1}, response={"id": 2}),
    ]
    assert labels(plan(*flows)) == []
    assert labels(plan(*flows, allow_mutating_methods=True)) == ["DELETE /notes/{id}", "PUT /notes/{id}"]


def test_examples_prefer_canaries_then_latest() -> None:
    flows = [raw(f"/notes/{n}", n=n, headers=AUTH_A, response={"title": "t"}) for n in range(1, 6)]
    flows[0] = raw("/notes/1", n=1, headers=AUTH_A, response={"title": CANARY})
    (endpoint,) = plan(*flows).endpoints
    assert [r.path for r in endpoint.examples] == ["/notes/1", "/notes/5", "/notes/4"]
    assert "authorization" not in endpoint.examples[0].headers


def test_disrupted_response_counts_with_its_original_status() -> None:
    (record,) = records(raw("/notes/1", headers=AUTH_A, response={"title": "x"}))
    chaos = FlowChaos(rule_id="r", effect="status", detail="", original_status=200)
    broken = record.model_copy(update={"status": 500, "chaos": chaos})
    assert labels(build_plan([broken], scope())) == ["GET /notes/{id}"]


# ---------------------------------------------------------------- karşılaştırma
def js(data: Any) -> bytes:
    return json.dumps(data).encode()


@pytest.mark.parametrize(
    ("left", "right", "low", "high"),
    [
        ({"title": "a", "body": "b"}, {"title": "a", "body": "b"}, 1, 1),
        ({"title": "a", "updated_at": 1}, {"title": "a", "updated_at": 2}, 1, 1),  # zaman alanı
        ({"title": "a", "at": "2026-12-14T10:00"}, {"title": "a", "at": "2026-12-15T11:00"}, 1, 1),
        ({"items": [{"t": "a"}, {"t": "b"}]}, {"items": [{"t": "b"}, {"t": "a"}]}, 1, 1),  # sıra önemsiz
        ({"title": "a", "body": "b"}, {"title": "c", "body": "d"}, 0, 0.5),
        ({"title": "a"}, {"error": "yetkiniz yok"}, 0, 0.1),
    ],
)
def test_similarity(left: Any, right: Any, low: float, high: float) -> None:
    value = similarity(js(left), js(right))
    assert value is not None
    assert low <= value <= high


@pytest.mark.parametrize("data", [{}, {"items": [], "total": 0}, {"id": 5, "createdAt": "x"}, {"ok": True}])
def test_empty_answers_prove_nothing(data: Any) -> None:
    assert similarity(js(data), js(data)) is None


def test_similarity_of_other_bodies() -> None:
    assert similarity(b"", b"") is None
    assert similarity(b"\x00\x01", b"\x00\x01") == 1
    assert similarity(b"\x00\x01", b"\x00\x02") == 0
    assert similarity(js({"a": "b"}), b"<html>giris</html>") == 0
    assert similarity(b"ali veli", b"ali veli") == 1


def test_canary_is_found_behind_json_escapes() -> None:
    assert body_canaries(('{"t": "' + CANARY.replace("A", "\\u0041", 1) + '"}').encode()) == {CANARY}


# ---------------------------------------------------------------- oturumlar
def credential(value: str, flow: str, *, name: str = "authorization", source: Any = "request_header") -> Any:
    return Credential(source, name, value, "api.test", 80, flow)


def test_sessions_split_at_the_second_login() -> None:
    store = SessionStore()
    store.add(credential("Bearer eski", "N000001"))
    store.add(credential(f"Bearer {TOKEN_A}", "N000002"))
    store.add(credential("c1", "N000002", name="sid", source="request_cookie"))
    sessions = UserSessions(scope(), store)
    sessions.freeze_user_a()
    a = {"authorization": f"Bearer {TOKEN_A}", "cookie": "sid=c1"}
    assert sessions.user_a("api.test", 80) == a
    assert sessions.user_b("api.test", 80) == {}
    assert not sessions.user_b_ready()
    store.add(credential("Bearer yenilenen-a", "N000003"))  # A'nın token'ı arada yenilendi: B sayılmaz
    assert not sessions.user_b_ready()
    sessions.start_user_b()
    assert not sessions.user_b_ready()
    store.add(
        credential("c2", "N000004", name="sid", source="request_cookie")
    )  # girişten önceki oturum çerezi
    assert not sessions.user_b_ready()
    store.add(credential(f"Bearer {TOKEN_B}", "N000005"))
    assert sessions.user_b_ready()
    assert sessions.user_b("api.test", 80)["authorization"] == f"Bearer {TOKEN_B}"
    assert sessions.user_a("api.test", 80) == a
    assert sessions.user_b("baska.test", 80) == {}  # token yalnızca görüldüğü adrese gider
    assert identity_headers(store, "api.test", 80, "N000009") == {}
    sessions.drop_user_b()  # giriş tamamlanmadı
    assert not sessions.user_b_ready()


def test_cookie_of_an_out_of_scope_host_does_not_hide_the_second_user() -> None:
    """Android'in bağlantı denetimi koşu sırasında www.google.com'dan çerez aldı."""
    store = SessionStore()
    store.add(credential(f"Bearer {TOKEN_A}", "N000001"))
    store.add(Credential("response_cookie", "SEARCH_SAMESITE", "x", "www.google.com", 80, "N000002"))
    sessions = UserSessions(scope(), store)
    sessions.freeze_user_a()
    assert sessions.user_a("www.google.com", 80)
    sessions.start_user_b()
    assert not sessions.user_b_ready()
    store.add(credential(f"Bearer {TOKEN_B}", "N000003"))
    assert sessions.user_b_ready()


def test_shared_api_key_is_not_a_second_user() -> None:
    store = SessionStore()
    store.add(credential("ortak-anahtar", "N000001", name="x-api-key"))
    store.add(credential(f"Bearer {TOKEN_A}", "N000001"))
    sessions = UserSessions(scope(), store)
    sessions.freeze_user_a()
    sessions.start_user_b()
    store.add(credential("ortak-anahtar", "N000002", name="x-api-key"))
    assert not sessions.user_b_ready()
    store.add(credential(f"Bearer {TOKEN_B}", "N000003"))
    assert sessions.user_b("api.test", 80) == {
        "x-api-key": "ortak-anahtar",
        "authorization": f"Bearer {TOKEN_B}",
    }


def test_scope_sessions_come_from_the_environment() -> None:
    headers = {"user_a": {"headers": {"Authorization": "Bearer ${env:T_A}"}}}
    with pytest.raises(ConfigError, match="T_A"):
        scope(sessions=headers).session_headers("user_a", {})
    sessions = UserSessions(scope(sessions=headers), None, {"T_A": TOKEN_A})
    assert sessions.user_a("api.test", 80) == {"authorization": f"Bearer {TOKEN_A}"}
    assert TOKEN_A in sessions.secrets()


# ---------------------------------------------------------------- kapı (zorunlu negatif testler)
class Server:
    """Sahte sunucu: gelen istekleri sayar."""

    def __init__(self, answer: Callable[[Any], Any] = lambda request: httpx.Response(200)) -> None:
        self.answer = answer
        self.seen: list[Any] = []

    def __call__(self, request: Any) -> Any:
        self.seen.append(request)
        return self.answer(request)


def client(server: Server, rules: ScopeConfig, clock: Clock | None = None, **kw: Any) -> GuardedHttpClient:
    return GuardedHttpClient(rules, clock or FakeClock(), transport=httpx.MockTransport(server), **kw)


@pytest.mark.parametrize(
    ("method", "url", "reason"),
    [
        ("GET", "https://evil.test/notes/1", "kapsam dışında"),
        ("GET", "http://api.test@evil.test/notes/1", "kapsam dışında"),
        ("GET", "http://api.test:81@evil.test/", "kapsam dışında"),
        ("PUT", f"{API}/notes/1", "izinli değil"),
        ("DELETE", f"{API}/notes/1", "izinli değil"),
        ("POST", f"{API}/notes", "yeniden gönderilemez"),
    ],
)
def test_forbidden_request_never_leaves(method: str, url: str, reason: str) -> None:
    server = Server()
    with client(server, scope()) as http, pytest.raises(ScopeViolation, match=reason):
        http.request(method, url)
    assert server.seen == []


def test_post_is_refused_even_when_mutating_is_allowed() -> None:
    server = Server()
    with client(server, scope(allow_mutating_methods=True)) as http:
        http.request("PUT", f"{API}/notes/1")
        with pytest.raises(ScopeViolation):
            http.request("POST", f"{API}/notes")
    assert [r.method for r in server.seen] == ["PUT"]


@pytest.mark.parametrize("broken", [{"authorization": {}}, {"network": {"allowed_hosts": ["api.test"]}}])
def test_gate_needs_statement_and_permission(broken: dict[str, Any]) -> None:
    server = Server()
    rules = ScopeConfig.model_validate({**scope().model_dump(), **broken})
    with client(server, rules) as http, pytest.raises(ScopeViolation):
        http.request("GET", f"{API}/notes/1")
    assert server.seen == []


def test_redirects_are_not_followed() -> None:
    server = Server(lambda r: httpx.Response(302, headers={"location": "https://evil.test/"}))
    with client(server, scope()) as http:
        assert http.request("GET", f"{API}/notes/1").status == 302
    assert len(server.seen) == 1


def test_request_limit() -> None:
    server = Server()
    with client(server, scope(max_requests=2)) as http:
        http.request("GET", f"{API}/a")
        http.request("GET", f"{API}/b")
        with pytest.raises(RequestLimitReached):
            http.request("GET", f"{API}/c")
    assert len(server.seen) == 2


def test_rate_limit_is_kept_without_bursts() -> None:
    clock = FakeClock()
    stamps: list[float] = []

    def answer(request: Any) -> Any:
        stamps.append(clock.now())
        clock.advance(0.05 if len(stamps) % 3 else 1.5)  # arada yavaş yanıt: hak birikmemeli
        return httpx.Response(200)

    with client(Server(answer), scope(rate_limit_rps=2), clock) as http:
        for _ in range(12):
            http.request("GET", f"{API}/a")
    gaps = [b - a for a, b in pairwise(stamps)]
    assert min(gaps) >= 0.5 - 1e-9


def test_emulator_address_reaches_this_computer() -> None:
    server = Server()
    with client(server, scope(allowed=["10.0.2.2:8000"]), emulator=True) as http:
        http.request("GET", "http://10.0.2.2:8000/notes/1")
        with pytest.raises(ScopeViolation):  # çevrilen adres kapsama eklenmiş sayılmaz
            http.request("GET", "http://127.0.0.1:8000/notes/1")
    (request,) = server.seen
    assert (request.url.host, request.headers["host"]) == ("127.0.0.1", "10.0.2.2:8000")


def test_network_error_is_an_answer() -> None:
    def fail(request: Any) -> Any:
        raise httpx.ConnectError("bağlanamadı", request=request)

    with client(Server(fail), scope()) as http:
        answer = http.request("GET", f"{API}/a")
    assert answer.status is None
    assert "ConnectError" in (answer.error or "")


# ---------------------------------------------------------------- yürütme ve karar
NOTE = {"id": 7, "title": CANARY, "body": "metin"}


def who(request: Any) -> str:
    return {f"Bearer {TOKEN_A}": "a", f"Bearer {TOKEN_B}": "b"}.get(
        request.headers.get("authorization", ""), ""
    )


def make_tester(
    tmp_path: Path, flows: Sequence[FlowRecord], server: Server, *, b: bool = True, **tests: Any
) -> AuthzTester:
    path = tmp_path / "flows.jsonl"
    path.write_text("".join(r.model_dump_json(exclude_defaults=True) + "\n" for r in flows), encoding="utf-8")
    users = {"user_a": TOKEN_A, **({"user_b": TOKEN_B} if b else {})}
    rules = scope(
        sessions={u: {"headers": {"Authorization": f"Bearer {t}"}} for u, t in users.items()}, **tests
    )
    return AuthzTester(
        rules,
        AuthzSection(),
        UserSessions(rules),
        path,
        tmp_path / "out",
        FakeClock(),
        client=lambda: client(server, rules),
    )


def check(tmp_path: Path, answer: Callable[[str], Any], flow: Any = None, **kw: Any) -> AuthzCheck:
    """`answer`: kullanıcı ("a", "b", "") → yanıt."""
    recorded = flow or raw("/notes/7", headers=AUTH_A, response=NOTE)
    outcome = make_tester(tmp_path, records(recorded), Server(lambda r: answer(who(r))), **kw).run()
    (found,) = outcome.checks
    return found


def reply(data: Any, status: int = 200) -> Any:
    return httpx.Response(status, json=data)


DENIED = reply({"detail": "yok"}, 403)


@pytest.mark.parametrize(
    ("b", "anonymous", "verdict", "rule"),
    [
        (reply(NOTE), DENIED, AuthzVerdict.IDOR_CONFIRMED, "AUTHZ-IDOR-001"),
        (DENIED, DENIED, AuthzVerdict.PROTECTED, None),
        (reply({"detail": "yok"}, 404), DENIED, AuthzVerdict.PROTECTED, None),
        (httpx.Response(302, headers={"location": "/login"}), DENIED, AuthzVerdict.PROTECTED, None),
        (reply({"error": "yetkiniz yok"}), DENIED, AuthzVerdict.PROTECTED, None),  # 200 içinde hata
        (reply({}, 500), DENIED, AuthzVerdict.INCONCLUSIVE, None),
        (reply({}, 429), DENIED, AuthzVerdict.INCONCLUSIVE, None),
        (reply(NOTE), reply(NOTE), AuthzVerdict.NO_AUTH, "AUTHZ-NOAUTH-001"),
    ],
)
def test_verdicts(tmp_path: Path, b: Any, anonymous: Any, verdict: AuthzVerdict, rule: str | None) -> None:
    found = check(tmp_path, lambda user: {"a": reply(NOTE), "b": b, "": anonymous}[user])
    assert found.verdict is verdict, found.reason
    candidate = candidate_for(found, 3)
    assert (candidate.rule_id if candidate else None) == rule
    if candidate is not None:
        assert candidate.confidence is Confidence.CONFIRMED  # canary kanıtı


def test_same_data_without_canary_is_only_likely(tmp_path: Path) -> None:
    plain = {"id": 7, "title": "Alışveriş", "body": "süt"}
    found = check(tmp_path, lambda user: reply(plain) if user else DENIED)
    candidate = candidate_for(found, 1)
    assert candidate is not None
    assert (candidate.rule_id, candidate.confidence) == ("AUTHZ-IDOR-002", Confidence.LIKELY)
    assert found.answers[AuthzIdentity.USER_B].similarity == 1


def test_echoed_request_value_is_not_proof(tmp_path: Path) -> None:
    """İstekteki canary'yi geri yazan uç nokta veri sızdırmaz."""

    def answer(user: str) -> Any:
        return reply({"query": CANARY, "owner": user, "rows": [user * 3]}) if user else DENIED

    flow = raw(f"/find/7?q={CANARY}", headers=AUTH_A, response={"query": CANARY})
    assert check(tmp_path, answer, flow).verdict is AuthzVerdict.PROTECTED


def test_expired_session_is_not_called_protected(tmp_path: Path) -> None:
    found = check(tmp_path, lambda user: DENIED)
    assert found.verdict is AuthzVerdict.INCONCLUSIVE
    assert "403" in found.reason
    assert list(found.answers) == [AuthzIdentity.USER_A]


def test_list_is_tried_only_without_credentials(tmp_path: Path) -> None:
    flow = raw("/admin/stats", headers=AUTH_A, response={"notes": 5})
    assert check(tmp_path, lambda user: reply({"notes": 5}), flow).verdict is AuthzVerdict.NO_AUTH
    found = check(tmp_path, lambda user: reply({"notes": 5}) if user else DENIED, flow)
    assert found.verdict is AuthzVerdict.PROTECTED
    assert AuthzIdentity.USER_B not in found.answers


def test_without_second_user_idor_stays_open(tmp_path: Path) -> None:
    found = check(tmp_path, lambda user: reply(NOTE) if user else DENIED, b=False)
    assert found.verdict is AuthzVerdict.INCONCLUSIVE
    assert "B kullanıcısının kimliği yok" in found.reason


def test_mutating_request_is_not_repeated_as_the_owner(tmp_path: Path) -> None:
    server = Server(lambda r: reply(NOTE) if who(r) else DENIED)
    flow = raw("/notes/7", "PUT", headers=AUTH_A, request={"title": CANARY}, response=NOTE)
    run = make_tester(tmp_path, records(flow), server, allow_mutating_methods=True).run()
    assert [who(r) for r in server.seen] == ["", "b"]
    assert json.loads(server.seen[1].content) == {"title": CANARY}
    assert run.checks[0].verdict is AuthzVerdict.IDOR_LIKELY  # canary istekte de var: kesin kanıt değil


def test_stronger_example_wins_and_stops(tmp_path: Path) -> None:
    flows = records(
        *(raw(f"/notes/{n}", n=n, headers=AUTH_A, response={"title": "t"}) for n in (1, 2, 3)),
    )
    server = Server(
        lambda r: (
            DENIED
            if not who(r) or (r.url.path == "/notes/3" and who(r) == "b")
            else reply({"title": CANARY if r.url.path == "/notes/2" else "sade metin"})
        )
    )
    outcome = make_tester(tmp_path, flows, server).run()
    assert outcome.checks[0].verdict is AuthzVerdict.IDOR_CONFIRMED
    assert outcome.checks[0].path == "/notes/2"
    assert "/notes/1" not in {r.url.path for r in server.seen}  # kesin sonuçtan sonra durur


def test_limit_and_stop_request_are_reported(tmp_path: Path) -> None:
    flows = records(
        *(raw(f"/r{n}/1", n=n, headers=AUTH_A, response={"title": "t"}) for n in (1, 2, 3)),
    )
    server = Server(lambda r: DENIED)
    summary = make_tester(tmp_path, flows, server, max_requests=2).run().summary
    assert (summary["planned"], summary["tested"], summary["requests"]) == (3, 2, 2)
    assert summary["stopped"] == "max_requests"
    assert make_tester(tmp_path, flows, server).run(lambda: True).summary["stopped"] == "interrupted"


def test_log_keeps_every_request_without_tokens(tmp_path: Path) -> None:
    check(tmp_path, lambda user: reply({**NOTE, "echo": TOKEN_B}) if user else DENIED)
    text = (tmp_path / "out/authz_flows.jsonl").read_text(encoding="utf-8")
    assert [json.loads(line)["identity"] for line in text.splitlines()] == ["user_a", "anonymous", "user_b"]
    assert TOKEN_A not in text
    assert TOKEN_B not in text


def test_plan_sends_nothing(tmp_path: Path) -> None:
    server = Server()
    assert len(make_tester(tmp_path, records(raw("/notes/1", headers=AUTH_A)), server).plan().endpoints) == 1
    assert server.seen == []


# ---------------------------------------------------------------- başlatma koşulları
FULL = """authorization: {statement: Sahibiyim, owner: Test, date: 2026-12-14}
network: {allowed_hosts: [api.test], active_tests: {authz: true}}
"""


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        (FULL.replace("owner: Test", "owner: ''"), "yetki beyanı eksik"),
        (FULL.replace("authz: true", "authz: false"), "izin yok"),
        (FULL.replace("[api.test]", "[]"), "allowed_hosts boş"),
    ],
)
def test_test_does_not_start(tmp_path: Path, text: str, reason: str) -> None:
    path = tmp_path / "scope.yaml"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(ConfigError, match=reason):
        checked_scope(path)


def test_run_needs_capture_and_a_real_server(tmp_path: Path) -> None:
    path = tmp_path / "scope.yaml"
    path.write_text(FULL, encoding="utf-8")

    def cfg(**network: Any) -> RunConfig:
        return RunConfig.model_validate(
            {"authz": {"enabled": True, "scope_file": str(path)}, "network": network}
        )

    assert authz_scope(RunConfig()) is None
    with pytest.raises(ConfigError, match="--enable-proxy"):
        authz_scope(cfg())
    with pytest.raises(ConfigError, match="offline-mock"):
        authz_scope(cfg(enabled=True, offline_mock={"file": "x"}))
    assert authz_scope(cfg(enabled=True)) is not None
