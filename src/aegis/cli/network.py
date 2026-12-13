"""Koşu komutlarının ağ yakalamayı kurması (`aegis run --enable-proxy`) — ADR 0029."""

from __future__ import annotations

import time

from aegis.core.config import RunConfig
from aegis.core.errors import ConfigError, ProxyError
from aegis.core.models import NetworkMode, Platform
from aegis.core.rundir import RunDir
from aegis.network.proxy_manager import INSTALL_HINT, ProxyManager, network_available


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
