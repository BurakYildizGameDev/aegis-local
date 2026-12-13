"""Proxy CA'sı — TDD-2 §7.3, ADR 0014. CA ilk kullanımda üretilir; özel anahtar `ca_dir`'den çıkmaz."""

from __future__ import annotations

from pathlib import Path

from aegis.core.errors import ProxyError
from aegis.network.proxy_manager import CA_CERT_NAME, INSTALL_HINT, default_ca_dir, network_available

KEY_SIZE = 2048  # mitmproxy'nin varsayılanı


def ensure_ca(ca_dir: Path | None = None) -> str:
    """CA sertifikasının PEM metni (yalnızca sertifika)."""
    folder = ca_dir or default_ca_dir()
    path = folder / CA_CERT_NAME
    if not path.is_file():
        if not network_available():
            raise ProxyError(INSTALL_HINT)
        from mitmproxy.certs import CertStore  # proxy dışında yalnızca CA üretirken gerekir

        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        CertStore.from_store(folder, "mitmproxy", KEY_SIZE)
    return path.read_text(encoding="ascii")
