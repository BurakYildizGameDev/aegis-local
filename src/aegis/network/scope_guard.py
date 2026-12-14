"""Aktif ağ isteklerinin tek kapısı — TDD-1 §14.5, TDD-2 §5 kural 6, ADR 0008.

Aracın sunucuya kendi adına gönderdiği her istek buradan geçer; `httpx` başka hiçbir modülde import edilmez
(`tests/unit/test_red_lines.py`). Her istekte sırayla: yetki beyanı ve host (`ScopeGuard`), yöntem izni,
istek sınırı, hız sınırı. Yönlendirmeler izlenmez: hedefi kapsam dışında olabilir.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from types import TracebackType
from typing import TYPE_CHECKING, Any, Self

from aegis.core.clock import Clock
from aegis.core.errors import AegisError, ScopeViolation
from aegis.core.network import netloc
from aegis.core.scope import ScopeConfig, ScopeGuard

if TYPE_CHECKING:
    import httpx

SAFE_METHODS = frozenset({"GET", "HEAD"})
MUTATING = frozenset({"PUT", "PATCH", "DELETE"})  # POST hiç gönderilmez: her seferinde yeni kayıt açar
MAX_BODY = 2 * 1024 * 1024
EMULATOR_HOST = "10.0.2.2"  # Android emülatöründe bu bilgisayarın adresi
LOOPBACK = "127.0.0.1"


class RequestLimitReached(AegisError):
    """`active_tests.max_requests` doldu."""


@dataclass(frozen=True)
class HttpAnswer:
    status: int | None
    headers: tuple[tuple[str, str], ...] = ()
    body: bytes = b""
    error: str | None = None

    @property
    def content_type(self) -> str:
        return next((v for k, v in self.headers if k.lower() == "content-type"), "")


class RateLimiter:
    """İstekler arası en az `1/rps` saniye; birikmiş hak yoktur, patlama yapmaz."""

    def __init__(self, rps: float, clock: Clock) -> None:
        self._interval = 1 / rps
        self._clock = clock
        self._next: float | None = None

    def wait(self) -> None:
        now = self._clock.now()
        if self._next is not None and self._next > now:
            self._clock.sleep(self._next - now)
            now = max(self._next, self._clock.now())
        self._next = now + self._interval


class GuardedHttpClient:
    def __init__(
        self,
        scope: ScopeConfig,
        clock: Clock,
        *,
        timeout_s: float = 10.0,
        verify: bool = True,
        emulator: bool = False,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        import httpx  # `network` ekstrası; modül onsuz da import edilebilir

        self._httpx = httpx
        self._guard = ScopeGuard(scope)
        self._tests = scope.network.active_tests
        self._limiter = RateLimiter(self._tests.rate_limit_rps, clock)
        self._emulator = emulator
        self.sent = 0
        # trust_env=False: ortamdaki HTTP_PROXY istekleri başka bir yere göndermesin.
        self._client = httpx.Client(
            follow_redirects=False, trust_env=False, timeout=timeout_s, verify=verify, transport=transport
        )

    def request(
        self, method: str, url: str, headers: Mapping[str, str] | None = None, content: bytes | None = None
    ) -> HttpAnswer:
        """Ağ hatası yanıtın `error` alanındadır. Kapsam ihlali ve dolan sınır istisnadır: istek gitmez."""
        method = method.upper()
        request = self._client.build_request(method, url, headers=dict(headers or {}), content=content)
        # httpx'in ayrıştırdığı adres denetlenir: bağlanılacak olan odur.
        self._check(method, str(request.url))
        if self.sent >= self._tests.max_requests:
            raise RequestLimitReached(f"en çok {self._tests.max_requests} istek gönderilebilir")
        if self._emulator and request.url.host == EMULATOR_HOST:
            port = request.url.port or (443 if request.url.scheme == "https" else 80)
            request.headers["host"] = netloc(EMULATOR_HOST, port)
            request.url = request.url.copy_with(host=LOOPBACK)
        self._limiter.wait()
        self.sent += 1
        return self._send(request)

    def _check(self, method: str, url: str) -> None:
        self._guard.check(url)
        if not self._tests.authz:
            raise ScopeViolation("yetkilendirme testine izin yok (scope.yaml → active_tests.authz: true)")
        if method in SAFE_METHODS:
            return
        if method not in MUTATING:
            raise ScopeViolation(f"{method} isteği yeniden gönderilemez")
        if not self._tests.allow_mutating_methods:
            raise ScopeViolation(f"{method} izinli değil (active_tests.allow_mutating_methods: false)")

    def _send(self, request: Any) -> HttpAnswer:
        try:
            response = self._client.send(request, stream=True)
            try:
                body = b""
                for chunk in response.iter_bytes():
                    body += chunk
                    if len(body) >= MAX_BODY:
                        break
            finally:
                response.close()
        except self._httpx.HTTPError as exc:
            return HttpAnswer(None, error=f"{type(exc).__name__}: {exc}"[:300])
        return HttpAnswer(response.status_code, tuple(response.headers.multi_items()), body[:MAX_BODY])

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None
    ) -> None:
        self.close()
