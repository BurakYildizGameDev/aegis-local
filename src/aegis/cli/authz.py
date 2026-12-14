"""Koşu komutlarının yetkilendirme testini kurması (`authz.enabled`, `aegis authz`) — ADR 0008."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from aegis.core.authz import USER_B_TRIGGER
from aegis.core.clock import Clock
from aegis.core.config import RunConfig
from aegis.core.errors import ConfigError
from aegis.core.scope import ScopeConfig, load_scope
from aegis.network.authz.sessions import UserSessions
from aegis.network.authz.tester import AuthzTester
from aegis.network.masking import FlowMasker
from aegis.network.scope_guard import GuardedHttpClient
from aegis.network.session_store import SessionStore

NO_USER_B = (
    "ikinci kullanıcı tanımlı değil: yalnızca kimliksiz erişim denenecek. `when: [authz_user_b]` olan bir "
    "setup flow ya da scope.yaml → sessions.user_b ekleyin"
)


def checked_scope(path: Path) -> ScopeConfig:
    """Kapsam dosyasını okur; yetki beyanı ya da izin eksikse test başlamaz."""
    scope = load_scope(path)
    if not scope.authorization.is_complete:
        raise ConfigError(
            f"{path}: yetki beyanı eksik (authorization: statement, owner, date); yetkilendirme testi "
            "başlatılmadı"
        )
    if not scope.network.active_tests.authz:
        raise ConfigError(f"{path}: yetkilendirme testine izin yok (network.active_tests.authz: true yazın)")
    if not scope.network.allowed_hosts:
        raise ConfigError(f"{path}: network.allowed_hosts boş; istek gönderilebilecek adres yok")
    return scope


def authz_scope(config: RunConfig) -> ScopeConfig | None:
    """`authz.enabled` koşusunun ön denetimi; koşu dizini oluşturulmadan önce çağrılır. Kapalıysa None."""
    if not config.authz.enabled:
        return None
    if not config.network.enabled:
        raise ConfigError("authz.enabled: true ağ yakalama ister (`--enable-proxy`)")
    if config.network.offline_mock.file is not None:
        raise ConfigError(
            "authz.enabled, --offline-mock ile kullanılamaz: kayıttan verilen yanıt sunucunun yetki "
            "denetimini göstermez"
        )
    scope = checked_scope(Path(config.authz.scope_file))
    for user in ("user_a", "user_b"):
        scope.session_headers(user)  # tanımsız ortam değişkeni şimdi bildirilsin
    return scope


def has_user_b(config: RunConfig, scope: ScopeConfig) -> bool:
    flows = any(USER_B_TRIGGER in flow.when for flow in config.setup_flows.values())
    return flows or bool(scope.session_headers("user_b"))


def build_tester(
    config: RunConfig,
    scope: ScopeConfig,
    clock: Clock,
    flows_path: Path,
    out_dir: Path,
    *,
    sessions: SessionStore | None = None,
    emulator: bool = False,
    skip_host: Callable[[str], bool] = lambda host: False,
) -> AuthzTester:
    def client() -> GuardedHttpClient:
        return GuardedHttpClient(
            scope,
            clock,
            timeout_s=config.authz.timeout_s,
            verify=not config.network.upstream_insecure,
            emulator=emulator,
        )

    return AuthzTester(
        scope,
        config.authz,
        UserSessions(scope, sessions),
        flows_path,
        out_dir,
        clock,
        masker=FlowMasker(config.redaction.patterns, config.secret_values()),
        client=client,
        skip_host=skip_host,
    )
