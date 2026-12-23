"""Windows PowerShell 5.1 ile kısa betik çalıştırma (kurucu ve kısayol okuma)."""

from __future__ import annotations

import os
import subprocess

from aegis.core.errors import InstallFailed


def run_powershell(script: str, timeout_s: float = 60.0, **values: str) -> tuple[int, str]:
    """(çıkış kodu, çıktı). Değerler betiğe değil ortam değişkenine yazılır: yol ya da ad komut olarak
    yorumlanamaz. 5.1 seçildi: Appx modülü orada."""
    prefix = "$ProgressPreference='SilentlyContinue'; [Console]::OutputEncoding=[Text.Encoding]::UTF8; "
    env = {k: v for k, v in os.environ.items() if k.upper() != "PSMODULEPATH"} | values
    command = ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", prefix + script]
    try:
        done = subprocess.run(command, capture_output=True, env=env, timeout=timeout_s, check=False)
    except subprocess.TimeoutExpired as exc:
        raise InstallFailed(f"PowerShell {timeout_s:.0f} saniyede bitmedi") from exc
    output = done.stdout + (done.stderr if done.returncode else b"")
    return done.returncode, output.decode("utf-8", errors="replace")
