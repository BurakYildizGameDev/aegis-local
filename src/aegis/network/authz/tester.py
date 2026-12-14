"""Yetkilendirme testi: planı uygular, yanıtları karşılaştırır — TDD-1 §14.5, ADR 0008.

Her örnek istek A, kimliksiz ve (kaynak isteğinde) B olarak gönderilir. Bir uç noktada kesin sonuç çıkınca
kalan örnekler denenmez. Uç noktalar sırayla birer örnekle dolaşılır: istek sınırı erken dolarsa her uç nokta
en az bir kez denenmiş olsun.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Callable, Sequence
from pathlib import Path

from aegis.core.authz import AuthzAnswer, AuthzCheck, AuthzIdentity, AuthzOutcome, AuthzVerdict
from aegis.core.clock import Clock
from aegis.core.config import AuthzSection
from aegis.core.scope import ScopeConfig
from aegis.network.authz.comparator import body_canaries, similarity
from aegis.network.authz.planner import (
    AuthzPlan,
    PlannedEndpoint,
    PlannedRequest,
    build_plan,
    query_canaries,
)
from aegis.network.authz.sessions import UserSessions
from aegis.network.flow_model import FlowRecord, read_records
from aegis.network.masking import FlowMasker
from aegis.network.scope_guard import MUTATING, GuardedHttpClient, HttpAnswer, RequestLimitReached

A, B, ANONYMOUS = AuthzIdentity.USER_A, AuthzIdentity.USER_B, AuthzIdentity.ANONYMOUS
FLOWS_NAME = "authz_flows.jsonl"
_RANK = (
    AuthzVerdict.IDOR_CONFIRMED,
    AuthzVerdict.NO_AUTH,
    AuthzVerdict.IDOR_LIKELY,
    AuthzVerdict.PROTECTED,
    AuthzVerdict.INCONCLUSIVE,
)
_FINAL = frozenset({AuthzVerdict.IDOR_CONFIRMED, AuthzVerdict.NO_AUTH})


class AuthzTester:
    """`core.authz.AuthzRunner`. `out_dir`: `authz_flows.jsonl` buraya yazılır (maskeli)."""

    def __init__(
        self,
        scope: ScopeConfig,
        config: AuthzSection,
        sessions: UserSessions,
        flows_path: Path,
        out_dir: Path,
        clock: Clock,
        *,
        masker: FlowMasker | None = None,
        client: Callable[[], GuardedHttpClient],
        skip_host: Callable[[str], bool] = lambda host: False,
    ) -> None:
        self.scope = scope
        self.config = config
        self.sessions = sessions
        self._flows_path = flows_path
        self._out = out_dir / FLOWS_NAME
        self._clock = clock
        self._masker = masker or FlowMasker()
        self._client = client
        self._skip_host = skip_host
        self._started = 0.0

    def freeze_user_a(self) -> None:
        self.sessions.freeze_user_a()

    def start_user_b(self) -> None:
        self.sessions.start_user_b()

    def drop_user_b(self) -> None:
        self.sessions.drop_user_b()

    def user_b_ready(self) -> bool:
        return self.sessions.user_b_ready()

    def plan(self) -> AuthzPlan:
        """İstek göndermez."""
        boundary = self.sessions.boundary
        records: list[FlowRecord] = [
            r
            for r in read_records(self._flows_path)
            if (not boundary or r.flow_id <= boundary) and not self._skip_host(r.host)
        ]
        return build_plan(records, self.scope, self.config.max_examples)

    def run(self, should_stop: Callable[[], bool] = lambda: False) -> AuthzOutcome:
        plan = self.plan()
        self._masker.learn(self.sessions.secrets())
        self._out.parent.mkdir(parents=True, exist_ok=True)
        self._out.write_text("", encoding="utf-8")
        self._started = self._clock.now()
        best: dict[int, AuthzCheck] = {}
        stopped: str | None = None
        with self._client() as client:
            rounds = max((len(e.examples) for e in plan.endpoints), default=0)
            for index, number in ((i, n) for n in range(rounds) for i in range(len(plan.endpoints))):
                endpoint = plan.endpoints[index]
                known = best.get(index)
                if number >= len(endpoint.examples) or (known is not None and known.verdict in _FINAL):
                    continue
                if should_stop():
                    stopped = "interrupted"
                    break
                try:
                    check = self._check(client, endpoint, endpoint.examples[number], number + 1)
                except RequestLimitReached:
                    stopped = "max_requests"
                    break
                if known is None or _RANK.index(check.verdict) < _RANK.index(known.verdict):
                    best[index] = check
                else:
                    best[index] = known.model_copy(update={"examples": number + 1})
            sent = client.sent
        elapsed = self._clock.now() - self._started
        checks = tuple(best[i] for i in sorted(best))
        return AuthzOutcome(checks=checks, summary=self._summary(plan, checks, sent, elapsed, stopped))

    def _summary(
        self, plan: AuthzPlan, checks: Sequence[AuthzCheck], sent: int, elapsed: float, stopped: str | None
    ) -> dict[str, object]:
        verdicts = Counter(c.verdict.value for c in checks)
        return {
            "planned": len(plan.endpoints),
            "tested": len(checks),
            "failed": sum(c.verdict.failed for c in checks),
            "inconclusive": verdicts[AuthzVerdict.INCONCLUSIVE.value],
            "requests": sent,
            "elapsed_s": round(elapsed, 1),
            "rate_limit_rps": self.scope.network.active_tests.rate_limit_rps,
            "user_b": self.user_b_ready(),
            "skipped": plan.skipped,
            **({"stopped": stopped} if stopped else {}),
        }

    # ------------------------------------------------------------ tek örnek
    def _check(
        self, client: GuardedHttpClient, endpoint: PlannedEndpoint, request: PlannedRequest, number: int
    ) -> AuthzCheck:
        user_a = self.sessions.user_a(endpoint.host, endpoint.port)
        user_b = self.sessions.user_b(endpoint.host, endpoint.port) if endpoint.resource else {}
        answers: dict[AuthzIdentity, HttpAnswer] = {}
        if request.method in MUTATING:
            # A'nın isteği yinelenmez (DELETE kaydı yok ederdi): kayıttaki başarılı yanıt taban çizgisidir.
            baseline = HttpAnswer(200, body=request.recorded)
        elif not user_a:
            return self._result(endpoint, request, number, {}, {}, "A kullanıcısının kimliği bilinmiyor")
        else:
            baseline = answers[A] = self._send(client, request, A, user_a)
            if not _ok(baseline):
                reason = (
                    f"A kullanıcısı kendi kaydını alamadı ({_shown(baseline)}): oturum ya da kayıt geçersiz"
                )
                return self._result(endpoint, request, number, answers, {}, reason)
        compared: dict[AuthzIdentity, tuple[float | None, bool]] = {}
        planted = body_canaries(baseline.body, baseline.content_type) - query_canaries(request)
        for identity, headers in ((ANONYMOUS, {}), (B, user_b)):
            if identity is B and not user_b:
                continue
            answer = answers[identity] = self._send(client, request, identity, headers)
            if _ok(answer):
                seen = body_canaries(answer.body, answer.content_type)
                alike = similarity(baseline.body, answer.body, baseline.content_type, answer.content_type)
                compared[identity] = (alike, bool(planted & seen))
                if identity is ANONYMOUS and self._leaks(compared[identity]):
                    break  # kimliksiz alınabilen kaydı B de alır: ikinci bir bulgu değildir
        return self._result(endpoint, request, number, answers, compared, None)

    def _leaks(self, compared: tuple[float | None, bool] | None) -> bool:
        if compared is None:
            return False
        alike, canary = compared
        return canary or (alike is not None and alike >= self.config.similarity_threshold)

    def _result(
        self,
        endpoint: PlannedEndpoint,
        request: PlannedRequest,
        number: int,
        answers: dict[AuthzIdentity, HttpAnswer],
        compared: dict[AuthzIdentity, tuple[float | None, bool]],
        problem: str | None,
    ) -> AuthzCheck:
        verdict, reason = (
            (AuthzVerdict.INCONCLUSIVE, problem)
            if problem is not None
            else self._verdict(endpoint, answers, compared)
        )
        return AuthzCheck(
            method=endpoint.method,
            scheme=endpoint.scheme,
            host=endpoint.host,
            port=endpoint.port,
            path_template=endpoint.path_template,
            path=request.path,
            resource=endpoint.resource,
            verdict=verdict,
            reason=reason,
            source_flow_id=request.flow_id,
            answers={who: self._answer(a, compared.get(who)) for who, a in answers.items()},
            examples=number,
        )

    def _verdict(
        self,
        endpoint: PlannedEndpoint,
        answers: dict[AuthzIdentity, HttpAnswer],
        compared: dict[AuthzIdentity, tuple[float | None, bool]],
    ) -> tuple[AuthzVerdict, str]:
        if self._leaks(compared.get(ANONYMOUS)):
            return (
                AuthzVerdict.NO_AUTH,
                f"kimliksiz istek A'nın verisini aldı ({_match(compared[ANONYMOUS])})",
            )
        if self._leaks(compared.get(B)):
            alike, canary = compared[B]
            verdict = AuthzVerdict.IDOR_CONFIRMED if canary else AuthzVerdict.IDOR_LIKELY
            return verdict, f"B kullanıcısı A'nın verisini aldı ({_match((alike, canary))})"
        if endpoint.resource and B not in answers:
            return AuthzVerdict.INCONCLUSIVE, "B kullanıcısının kimliği yok: yalnızca kimliksiz denendi"
        decisive = B if endpoint.resource else ANONYMOUS
        answer = answers[decisive]
        if _ok(answer):
            if compared[decisive][0] is None:
                return AuthzVerdict.INCONCLUSIVE, "yanıt ayırt edici veri taşımıyor"
            return AuthzVerdict.PROTECTED, "yanıt A'nınkinden farklı"
        if answer.status in {401, 403, 404} or (answer.status is not None and 300 <= answer.status < 400):
            return AuthzVerdict.PROTECTED, f"reddedildi ({answer.status})"
        return AuthzVerdict.INCONCLUSIVE, f"yanıt değerlendirilemedi ({_shown(answer)})"

    def _answer(self, answer: HttpAnswer, compared: tuple[float | None, bool] | None) -> AuthzAnswer:
        alike, canary = compared or (None, False)
        return AuthzAnswer(
            status=answer.status,
            error=self._masker.redact(answer.error) if answer.error else None,
            body_size=len(answer.body),
            similarity=round(alike, 3) if alike is not None else None,
            canary=canary,
            excerpt=self._masker.excerpt(answer.body, answer.content_type),
        )

    # ------------------------------------------------------------ istek
    def _send(
        self,
        client: GuardedHttpClient,
        request: PlannedRequest,
        identity: AuthzIdentity,
        headers: dict[str, str],
    ) -> HttpAnswer:
        merged = {**request.headers, **headers}
        answer = client.request(request.method, request.url, merged, request.body)
        row = {
            "ts": round(self._clock.now() - self._started, 3),
            "identity": identity.value,
            "method": request.method,
            "url": self._masker.redact(request.url),
            "source_flow_id": request.flow_id,
            "req_headers": self._masker.headers(merged.items()),
            "status": answer.status,
            "error": self._masker.redact(answer.error) if answer.error else None,
            "resp_headers": self._masker.headers(answer.headers),
            "resp_body_size": len(answer.body),
            "resp_body_excerpt": self._masker.excerpt(answer.body, answer.content_type),
        }
        with self._out.open("a", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        return answer


def _ok(answer: HttpAnswer) -> bool:
    return answer.status is not None and 200 <= answer.status < 300


def _shown(answer: HttpAnswer) -> str:
    return str(answer.status) if answer.status is not None else (answer.error or "yanıt yok")


def _match(compared: tuple[float | None, bool]) -> str:
    alike, canary = compared
    if canary:
        return "aracın A'nın hesabına yazdığı değer yanıtta"
    return f"yanıt %{(alike or 0) * 100:.0f} aynı"
