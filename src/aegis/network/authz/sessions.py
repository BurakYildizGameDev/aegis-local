"""A ve B kullanıcılarının kimlik başlıkları — TDD-1 §14.5, TDD-2 §12, ADR 0008.

İki kaynak vardır: koşuda yakalanan kimlik (`SessionStore`, yalnızca bellekte) ve `scope.yaml`'daki
`sessions`. Kapsam dosyasındaki önceliklidir. Yakalanan kimlik yalnızca görüldüğü adrese (host + port)
gönderilir. Kapsam dışındaki adreslerin kimlikleri hesaba katılmaz: test oraya istek göndermez.
"""

from __future__ import annotations

from collections.abc import Mapping

from aegis.core.network import netloc
from aegis.core.scope import ScopeConfig, ScopeGuard
from aegis.network.session_store import SessionStore

Headers = dict[str, str]


def identity_headers(store: SessionStore, host: str, port: int, after: str = "") -> Headers:
    """Uygulamanın bu adrese en son gönderdiği kimlik başlıkları; çerezler tek başlıkta."""
    headers: Headers = {}
    cookies: list[str] = []
    for name, credential in store.latest(host, port, after).items():
        if credential.source == "request_header":
            headers[name] = credential.value
        elif credential.value:
            cookies.append(f"{name}={credential.value}")
    if cookies:
        headers["cookie"] = "; ".join(cookies)
    return headers


class UserSessions:
    def __init__(
        self, scope: ScopeConfig, store: SessionStore | None = None, env: Mapping[str, str] | None = None
    ) -> None:
        self._store = store
        self._guard = ScopeGuard(scope)
        self._given_a = _lower(scope.session_headers("user_a", env))
        self._given_b = _lower(scope.session_headers("user_b", env))
        self._frozen: dict[tuple[str, int], Headers] | None = None
        self.boundary: str | None = None  # A'nın son akışı
        # B girişinden önceki son akış. A'nınkinden ayrıdır: arada A'nın yenilenen token'ı görülebilir ve B
        # sanılsa A kendi kaydını okurken IDOR raporlanırdı.
        self._b_after: str | None = None

    def freeze_user_a(self) -> None:
        store = self._store or SessionStore()
        self.boundary = store.last_flow_id()
        self._frozen = {(host, port): identity_headers(store, host, port) for host, port in store.hosts()}

    def user_a(self, host: str, port: int) -> Headers:
        if self._given_a:
            return self._given_a
        if self._frozen is None:
            self.freeze_user_a()
        return (self._frozen or {}).get((host.lower(), port), {})

    def start_user_b(self) -> None:
        self._b_after = (self._store or SessionStore()).last_flow_id()

    def drop_user_b(self) -> None:
        self._b_after = None

    def user_b(self, host: str, port: int) -> Headers:
        """A'nınkiyle aynıysa boş: ikinci kullanıcı değildir."""
        user_a = self.user_a(host, port)
        if self._given_b:
            return {} if self._given_b == user_a else self._given_b
        if self._store is None or self._b_after is None:
            return {}
        found = identity_headers(self._store, host, port, self._b_after)
        # Yalnızca ortak bir API anahtarı görüldüyse B henüz giriş yapmamıştır: reddedilmesi koruma kanıtı
        # olmazdı.
        return found if user_a.keys() <= found.keys() and found != user_a else {}

    def user_b_ready(self) -> bool:
        if self._given_b:
            return True
        hosts = self._store.hosts() if self._store is not None else ()
        # A'nın kimlik gönderdiği her adreste B'ninki de beklenir: giriş isteği başka bir porta gidebilir.
        # Yalnız kapsamdakiler. Ölçüldü: Android'in bağlantı denetimi www.google.com'dan çerez aldı, B orada
        # hiç görülmeyeceği için bütün giriş süresi beklendi ve rapor "ikinci kullanıcı yok" dedi.
        wanted = [
            (host, port)
            for host, port in hosts
            if self._guard.is_allowed(f"http://{netloc(host, port)}/") and self.user_a(host, port)
        ]
        return bool(wanted) and all(self.user_b(host, port) for host, port in wanted)

    def secrets(self) -> tuple[str, ...]:
        """Maskeleyiciye verilecek değerler."""
        given = [*self._given_a.values(), *self._given_b.values()]
        values = [part for value in given for part in (value, value.partition(" ")[2]) if part]
        return (*values, *(self._store.secret_values() if self._store is not None else ()))


def _lower(headers: Headers) -> Headers:
    return {name.lower(): value for name, value in headers.items()}
