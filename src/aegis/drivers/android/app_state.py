"""Uygulama durumu yardımcıları (saf) — TDD-2 §6.12 durum sıfırlama, TDD-2 §10 kapsam ölçüsü.

- `parse_granted_runtime_permissions`: `dumpsys package <pkg>` çıktısından verilmiş çalışma zamanı
  izinleri. `pm clear` izinleri de sıfırlar; CLEAR_DATA sonrası bunlar `pm grant` ile geri verilir
  (kurulumda `-g` ile verilenler + koşu öncesi verilmiş olanlar).
- `snapshot_name`: `aegis_<pkg>_<port>_<apkhash8>` (proxy portu ve APK değişince snapshot geçersiz).
- `declared_screens`: manifest Activity'leri → kısa ad (`.MainActivity`); launcher ve kütüphane
  Activity'leri (androidx., com.google. …) kapsama paydasına girmez.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable
from pathlib import Path

_GRANTED = re.compile(r"^\s+([A-Za-z0-9_.]+): granted=true\b")
_APP_UID = re.compile(r"^\s+(?:appId|userId)=(\d+)", re.MULTILINE)
SNAPSHOT_PREFIX = "aegis_"


def parse_app_uid(text: str) -> int | None:
    """`dumpsys package <pkg>`: uygulamanın kullanıcı kimliği (API 33+ `appId=`, öncesi `userId=`)."""
    match = _APP_UID.search(text)
    return int(match.group(1)) if match else None


def parse_granted_runtime_permissions(text: str) -> list[str]:
    """İlk kullanıcının (User 0) `runtime permissions:` bölümündeki `granted=true` izinler."""
    granted: list[str] = []
    inside = False
    indent = 0
    for line in text.splitlines():
        stripped = line.strip()
        if stripped == "runtime permissions:":
            if granted:
                break  # ikinci kullanıcının bölümü
            inside = True
            indent = len(line) - len(line.lstrip())
            continue
        if not inside:
            continue
        current = len(line) - len(line.lstrip())
        if stripped and current <= indent:
            inside = False
            if granted:
                break
            continue
        match = _GRANTED.match(line)
        if match:
            granted.append(match.group(1))
    return list(dict.fromkeys(granted))


def apk_hash8(paths: Iterable[Path]) -> str:
    digest = hashlib.sha256()
    for path in paths:
        with path.open("rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                digest.update(chunk)
    return digest.hexdigest()[:8]


def snapshot_name(package: str, port: int, hash8: str) -> str:
    safe = re.sub(r"[^A-Za-z0-9._-]", "_", package)
    return f"{SNAPSHOT_PREFIX}{safe}_{port}_{hash8}"


def stale_snapshots(existing: Iterable[str], package: str, keep: str) -> list[str]:
    """Aynı paketin eski aegis snapshot'ları (disk: her biri RAM boyutunda olabilir)."""
    prefix = f"{SNAPSHOT_PREFIX}{re.sub(r'[^A-Za-z0-9._-]', '_', package)}_"
    return [name for name in existing if name.startswith(prefix) and name != keep]


def short_activity(package: str, activity: str) -> str:
    if activity.startswith(package + "."):
        return activity[len(package) :]
    return activity


def declared_screens(
    activities: Iterable[str], package: str, launcher: str | None, ignore_prefixes: Iterable[str]
) -> tuple[str, ...]:
    prefixes = tuple(ignore_prefixes)
    full_launcher = launcher if launcher is None or not launcher.startswith(".") else package + launcher
    out = []
    for activity in activities:
        full = package + activity if activity.startswith(".") else activity
        if full == full_launcher or full.startswith(prefixes):
            continue
        out.append(short_activity(package, full))
    return tuple(dict.fromkeys(out))
