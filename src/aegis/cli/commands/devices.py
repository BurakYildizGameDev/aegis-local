"""`aegis devices` — bağlı cihaz/emülatörler ve tanımlı AVD'ler."""

from __future__ import annotations

import typer

from aegis.core.errors import ExitCode
from aegis.drivers.android.adb import AdbClient
from aegis.drivers.android.emulator import list_avds
from aegis.drivers.android.sdk import find_sdk_tools


def devices() -> None:
    """Bağlı Android cihaz/emülatörlerini ve AVD'leri listeler."""
    tools = find_sdk_tools()
    if tools.adb is None:
        typer.echo("adb bulunamadı; `aegis doctor --platform android` ile ayrıntı alın", err=True)
        raise typer.Exit(int(ExitCode.CONFIG_ERROR))
    found = AdbClient(tools.adb).list_devices()
    typer.echo("Bağlı cihazlar:" if found else "Bağlı cihaz yok.")
    for device in found:
        model = device.properties.get("model", "")
        kind = "emülatör" if device.is_emulator else "cihaz"
        typer.echo(f"  {device.serial:<20} {device.state:<13} {kind:<9} {model}")
    if tools.emulator is not None:
        avds = list_avds(tools.emulator)
        typer.echo(f"AVD'ler: {', '.join(avds) if avds else 'yok'}")
