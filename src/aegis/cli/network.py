"""Koşu komutlarının ağ yakalamayı kurması (`aegis run --enable-proxy`) — ADR 0029."""

from __future__ import annotations

import time
from collections.abc import Sequence
from pathlib import Path

from aegis.core.config import RunConfig
from aegis.core.errors import ConfigError, ProxyError
from aegis.core.models import NetworkMode, Platform
from aegis.core.rundir import RunDir
from aegis.core.scope import load_scope
from aegis.network.proxy_manager import INSTALL_HINT, ProxyManager, network_available
from aegis.oracles.base import Oracle
from aegis.oracles.network.cleartext import CleartextOracle
from aegis.oracles.network.duplicate_request import DuplicateRequestOracle
from aegis.oracles.network.reflection import ReflectionOracle
from aegis.oracles.network.server_error import ServerErrorOracle
from aegis.oracles.network.third_party import ThirdPartyLeakOracle
from aegis.oracles.network.tls_failure import TlsFailureOracle


def network_oracles(first_party: Sequence[str] = ()) -> list[Oracle]:
    return [
        TlsFailureOracle(),
        CleartextOracle(),
        DuplicateRequestOracle(),
        ServerErrorOracle(),
        ReflectionOracle(),
        ThirdPartyLeakOracle(first_party),
    ]


def first_party_hosts(config: RunConfig) -> tuple[str, ...]:
    """Kapsam dosyasındaki `network.allowed_hosts`: uygulamanın kendi sunucuları. Dosya yoksa boş."""
    path = Path(config.authz.scope_file)
    return load_scope(path).network.allowed_hosts if path.is_file() else ()


def capture_wanted(config: RunConfig, platform: Platform) -> bool:
    """Ağ yakalama istendi mi ve yapılabilir mi? Koşu dizini oluşturulmadan önce çağrılır."""
    network = config.network
    if not network.enabled or network.mode is NetworkMode.NONE:
        return False
    if platform is not Platform.ANDROID:
        raise ConfigError("ağ yakalama yalnızca `--platform android` ile çalışır")
    if network.mode is not NetworkMode.SYSTEM_PROXY:
        raise ConfigError(f"network.mode: {network.mode.value} henüz yok; `system_proxy` kullanın")
    if network.ca_strategy in {"system_store_root", "apex_inject"}:
        raise ConfigError(f"network.ca_strategy: {network.ca_strategy} henüz yok; `auto` kullanın")
    if not network_available():
        raise ProxyError(INSTALL_HINT)
    return True


def build_capture(config: RunConfig, run_dir: RunDir, title: str) -> ProxyManager:
    """Olay günlüğü açıldıktan hemen sonra çağrılır: akışların zaman sıfırı olay günlüğününkiyle aynıdır."""
    return ProxyManager(
        run_dir.network_dir,
        port=config.network.port,
        epoch=time.time(),
        keep_raw=config.network.record_offline_mock,
        upstream_insecure=config.network.upstream_insecure,
        redaction_patterns=config.redaction.patterns,
        secret_values=config.secret_values(),
        title=title,
    )
