"""(W11) `launch: shell`: kısayol (`.lnk`) ve App Paths kaydından başlatılacak programı bulur.

Kabuk uygulamayı kendisi açarsa süreç kimliği alınamaz; bu yüzden kısayolun hedefi, argümanları ve çalışma
klasörü okunur, süreci araç başlatır.
"""

from __future__ import annotations

import ctypes
import json
import os
import sys
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath

from aegis.core.errors import ConfigError
from aegis.drivers.windows import win32
from aegis.drivers.windows.powershell import run_powershell

_APP_PATHS = r"Software\Microsoft\Windows\CurrentVersion\App Paths"
# WScript.Shell kullanılmaz: dosya adını ANSI'ye çevirir, "Kısayol.lnk" yerine "Kisayol.lnk" arar.
_READ = """
$folder = (New-Object -ComObject Shell.Application).NameSpace([IO.Path]::GetDirectoryName($env:AEGIS_LNK))
$s = $folder.ParseName([IO.Path]::GetFileName($env:AEGIS_LNK)).GetLink
ConvertTo-Json -Compress @{ target = $s.Path; args = $s.Arguments; cwd = $s.WorkingDirectory }
"""


@dataclass(frozen=True)
class Shortcut:
    exe: Path
    args: tuple[str, ...]
    cwd: Path | None


def read_shortcut(path: Path) -> Shortcut:
    win32.require_windows("Kısayol yalnızca Windows'ta okunur")
    code, output = run_powershell(_READ, AEGIS_LNK=str(path))
    try:
        data = json.loads(output) if code == 0 else None
    except ValueError:
        data = None
    if not isinstance(data, dict):
        raise ConfigError(f"Kısayol okunamadı: {path.name}")
    target, folder = str(data.get("target") or ""), str(data.get("cwd") or "")
    parts = [p.casefold() for p in PureWindowsPath(target).parts]
    # MSI'ın "tanıtılan" kısayolu programı değil, Windows\Installer altındaki simgeyi gösterir.
    advertised = parts[1:3] == ["windows", "installer"]
    exe = Path(target)
    if advertised or exe.suffix.lower() != ".exe" or not exe.is_file():
        raise ConfigError(f"Kısayol doğrudan bir .exe göstermiyor ({target or 'boş'}); .exe yolunu verin")
    cwd = Path(os.path.expandvars(folder)) if folder else None
    return Shortcut(exe, split_args(str(data.get("args") or "")), cwd if cwd and cwd.is_dir() else None)


def split_args(text: str) -> tuple[str, ...]:
    """Argüman dizgesini Windows'un kendi kuralıyla böler."""
    if not text.strip():
        return ()
    shell32 = win32._windll_type()("shell32", use_last_error=True)
    split = shell32.CommandLineToArgvW
    split.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_int)]
    split.restype = ctypes.POINTER(wintypes.LPWSTR)
    free = win32._windll_type()("kernel32").LocalFree
    free.argtypes = [ctypes.c_void_p]
    free.restype = ctypes.c_void_p
    count = ctypes.c_int()
    found = split(f"x {text}", ctypes.byref(count))
    if not found:
        raise ConfigError("Kısayolun argümanları okunamadı")
    try:
        return tuple(str(found[i]) for i in range(1, count.value))
    finally:
        free(ctypes.cast(found, ctypes.c_void_p))


def find_app_path(name: str) -> Path:
    """`notepad++` ya da `notepad++.exe` → App Paths kaydındaki tam yol (önce kullanıcı, sonra makine)."""
    win32.require_windows("App Paths yalnızca Windows'ta okunur")
    if PureWindowsPath(name).name != name:
        raise ConfigError("launch: shell için var olan bir kısayol ya da App Paths'teki program adını verin")
    if sys.platform == "win32":
        import winreg

        key = name if name.lower().endswith(".exe") else f"{name}.exe"
        for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            try:
                value = winreg.QueryValue(hive, f"{_APP_PATHS}\\{key}")
            except OSError:
                continue
            exe = Path(os.path.expandvars(value.strip().strip('"')))
            if exe.suffix.lower() == ".exe" and exe.is_file():
                return exe
    raise ConfigError(f"App Paths kaydında bulunamadı: {name}")
