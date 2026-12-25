"""Koşu komutlarının ağ yakalamayı kurması (`aegis run --enable-proxy`) — ADR 0029."""

from __future__ import annotations

import re
import time
from collections.abc import Sequence
from pathlib import Path

from aegis.core.config import RunConfig
from aegis.core.errors import ConfigError, ProxyError
from aegis.core.models import NetworkMode, Platform
from aegis.core.network import ChaosPin
from aegis.core.rundir import RunDir
from aegis.core.scope import load_scope
from aegis.engine.payloads import resolve_payload_path
from aegis.network.chaos import ChaosRules, load_chaos_rules
from aegis.network.proxy_manager import INSTALL_HINT, ProxyManager, network_available
from aegis.oracles.base import Oracle
from aegis.oracles.network.authz import AuthzOracle
from aegis.oracles.network.chaos_resilience import ChaosResilienceOracle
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
        ChaosResilienceOracle(),
        AuthzOracle(),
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
    if platform not in (Platform.ANDROID, Platform.WINDOWS):
        raise ConfigError("ağ yakalama yalnızca `--platform android` ve `--platform windows` ile çalışır")
    if platform is Platform.WINDOWS and network.mode is not NetworkMode.SYSTEM_PROXY:
        raise ConfigError(
            f"network.mode: {network.mode.value} Windows'ta yok; `system_proxy` kullanın (proxy yalnız test "
            "edilen uygulamaya verilir)"
        )
    if network.mode is NetworkMode.LOCAL_CAPTURE:
        raise ConfigError(
            "network.mode: local_capture Android'de yok; `system_proxy` ya da `wireguard` kullanın"
        )
    if not network_available():
        raise ProxyError(INSTALL_HINT)
    _check_recording(config)
    _chaos_rules(config)  # hatalı kural dosyası cihaz hazırlanmadan önce bildirilsin
    return True


def _check_recording(config: RunConfig) -> None:
    name = config.network.offline_mock.file
    if name is None:
        return
    try:
        with Path(name).open("rb") as fh:
            head = fh.read(12)
    except OSError as exc:
        raise ConfigError(f"çevrimdışı kayıt okunamadı ({name}): {exc}") from exc
    if not re.match(rb"\d+:", head):  # mitmproxy akış dosyası uzunlukla başlar
        raise ConfigError(f"{name}: akış kaydı değil; bir koşunun `network/flows.mitm` dosyasını verin")


def _chaos_rules(config: RunConfig) -> ChaosRules | None:
    chaos = config.network.chaos
    return load_chaos_rules(resolve_payload_path(chaos.rules_file)) if chaos.enabled else None


def build_capture(
    config: RunConfig,
    run_dir: RunDir,
    title: str,
    emulator: bool = False,
    seed: int = 0,
    pin: ChaosPin | None = None,
    app_only: bool = False,
) -> ProxyManager:
    """Olay günlüğü açıldıktan hemen sonra çağrılır: akışların zaman sıfırı olay günlüğününkiyle aynıdır.
    Arada cihaz sorgusu yapılırsa akışlar o kadar erken görünür ve yanlış aksiyona bağlanır."""
    return ProxyManager(
        run_dir.network_dir,
        port=config.network.port,
        epoch=time.time(),
        keep_raw=config.network.record_offline_mock,
        raw_max_bytes=config.network.raw_log_max_mb * 1024 * 1024,
        upstream_insecure=config.network.upstream_insecure,
        read_only=config.network.read_only,
        redaction_patterns=config.redaction.patterns,
        secret_values=config.secret_values(),
        title=title,
        emulator=emulator,
        app_only=app_only,
        wireguard_port=config.network.wireguard_port
        if config.network.mode is NetworkMode.WIREGUARD
        else None,
        chaos_rules=_chaos_rules(config),
        chaos_seed=seed,
        chaos_pin=pin,
        mock=config.network.offline_mock,
    )
