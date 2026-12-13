"""WireGuard istemcisinin yapılandırması — TDD-2 §7.2, ADR 0032.

Anahtarlar mitmproxy'nin biçimiyle CA dizininde durur ve koşular arasında değişmez: kullanıcı tüneli cihaza
bir kez ekler. Uçlar yalnızca bu bilgisayardadır (proxy 127.0.0.1'i dinler, emülatör `10.0.2.2` ile ulaşır).
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from aegis.core.errors import ProxyError
from aegis.core.network import tunnel_name

KEYS_FILE = "wireguard.conf"  # mitmproxy'nin confdir'de aradığı ad
EMULATOR_HOST = "10.0.2.2"
_CONFIG = """[Interface]
PrivateKey = {private}
Address = 10.0.0.1/32
DNS = 10.0.0.53
IncludedApplications = {package}

[Peer]
PublicKey = {public}
AllowedIPs = 0.0.0.0/0
Endpoint = {host}:{port}
"""


def ensure_keys(ca_dir: Path) -> tuple[str, str]:
    """(sunucunun özel anahtarı, istemcinin özel anahtarı); yoksa üretir."""
    from mitmproxy_rs import wireguard

    path = ca_dir / KEYS_FILE
    if not path.exists():
        ca_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        keys = {"server_key": wireguard.genkey(), "client_key": wireguard.genkey()}
        write_private(path, json.dumps(keys, indent=4))
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return str(data["server_key"]), str(data["client_key"])
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise ProxyError(f"WireGuard anahtarları okunamadı ({path}): {type(exc).__name__}") from exc


def client_config(ca_dir: Path, package: str, port: int) -> str:
    from mitmproxy_rs import wireguard

    server, client = ensure_keys(ca_dir)
    return _CONFIG.format(
        private=client, public=wireguard.pubkey(server), package=package, host=EMULATOR_HOST, port=port
    )


def write_client_config(ca_dir: Path, package: str, port: int, out: Path | None = None) -> Path:
    path = out or ca_dir.parent / "wireguard" / f"{tunnel_name(package)}.conf"
    path.parent.mkdir(parents=True, exist_ok=True)
    write_private(path, client_config(ca_dir, package, port))
    return path


def write_private(path: Path, text: str) -> None:
    """Özel anahtar içerir: POSIX'te yalnızca sahibi okuyabilir."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
