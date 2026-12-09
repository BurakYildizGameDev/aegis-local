"""Gerçek cihaz/emülatör testleri: `uv run pytest -m device`.

Hedef cihaz `AEGIS_DEVICE` (varsayılan: tek çevrimiçi cihaz). Cihaz yoksa testler atlanır.
"""

from __future__ import annotations

import os

import pytest

from aegis.drivers.android.adb import AdbClient
from aegis.drivers.android.sdk import find_sdk_tools


@pytest.fixture(scope="session")
def adb() -> AdbClient:
    tools = find_sdk_tools()
    if tools.adb is None:
        pytest.skip("adb bulunamadı")
    client = AdbClient(tools.adb)
    online = [d.serial for d in client.list_devices() if d.online]
    serial = os.environ.get("AEGIS_DEVICE") or (online[0] if len(online) == 1 else None)
    if serial is None or serial not in online:
        pytest.skip(f"tek çevrimiçi cihaz yok (bağlı: {online}); AEGIS_DEVICE ile seçin")
    return client.for_serial(serial)
