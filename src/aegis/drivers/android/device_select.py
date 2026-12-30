"""Android cihazı seçme ve gerekirse AVD başlatma."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

from aegis.core.config import RunConfig
from aegis.core.errors import ConfigError
from aegis.drivers.android.adb import AdbClient
from aegis.drivers.android.emulator import EmulatorHandle, find_running, kill, start_avd, wait_boot
from aegis.drivers.android.sdk import find_sdk_tools


def select_device(
    config: RunConfig,
    log_dir: Path,
    *,
    tools: Any = None,
    adb_factory: Any = AdbClient,
    find_running_fn: Any = find_running,
    start_avd_fn: Any = start_avd,
    wait_boot_fn: Any = wait_boot,
    kill_fn: Any = kill,
) -> tuple[AdbClient, EmulatorHandle | None]:
    """Cihazı seçer; yoksa config'teki AVD'yi başlatıp açılışını bekler."""
    cfg = config.platform.android
    tools = tools or find_sdk_tools()
    if tools.adb is None:
        raise ConfigError("adb bulunamadı: `aegis doctor --platform android` ile ayrıntı alın")
    adb = adb_factory(tools.adb)
    online = [d.serial for d in adb.list_devices() if d.online]
    if cfg.device_serial and (cfg.device_serial in online or not cfg.avd_name):
        return adb.for_serial(cfg.device_serial), None
    if cfg.avd_name:
        running = find_running_fn(adb, cfg.avd_name)
        if running:
            return adb.for_serial(running), EmulatorHandle(avd=cfg.avd_name, serial=running, owned=False)
        if tools.emulator is None:
            raise ConfigError("emulator ikilisi bulunamadı: `aegis doctor --platform android`")
        print(f"emülatör başlatılıyor: {cfg.avd_name}", file=sys.stderr)
        handle = start_avd_fn(
            tools.emulator,
            adb,
            cfg.avd_name,
            headless=cfg.headless,
            gpu=cfg.emulator_gpu,
            log_path=log_dir / "emulator.log",
        )
        device = adb.for_serial(handle.serial)
        try:
            wait_boot_fn(device, cfg.boot_timeout_s, handle=handle)
        except BaseException:
            kill_fn(device, handle)
            raise
        return device, handle
    if len(online) == 1:
        return adb.for_serial(online[0]), None
    return adb, None
