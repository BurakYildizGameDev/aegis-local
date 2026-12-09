"""Android SDK ve araç yolları — TDD-2 §3.1, yol haritası A3 "Riskler".

Arama sırası: `ANDROID_HOME` → `ANDROID_SDK_ROOT` → `C:\\android-sdk` (Windows) →
`~/Android/Sdk` → `%LOCALAPPDATA%\\Android\\Sdk` (Windows) / `~/Library/Android/sdk` (macOS);
SDK bulunamazsa araçlar `PATH`'te aranır.
"""

from __future__ import annotations

import os
import shutil
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class SdkTools:
    sdk_root: Path | None
    adb: Path | None
    emulator: Path | None
    searched: tuple[Path, ...]


def _exe(name: str) -> str:
    return f"{name}.exe" if sys.platform == "win32" else name


def candidate_roots(env: Mapping[str, str] | None = None) -> list[Path]:
    env = os.environ if env is None else env
    roots: list[Path] = []
    for var in ("ANDROID_HOME", "ANDROID_SDK_ROOT"):
        if env.get(var):
            roots.append(Path(env[var]))
    home = Path(env.get("USERPROFILE") or env.get("HOME") or Path.home())
    if sys.platform == "win32":
        roots.append(Path("C:/android-sdk"))
        roots.append(home / "Android" / "Sdk")
        if env.get("LOCALAPPDATA"):
            roots.append(Path(env["LOCALAPPDATA"]) / "Android" / "Sdk")
    elif sys.platform == "darwin":
        roots.append(home / "Library" / "Android" / "sdk")
    else:
        roots.append(home / "Android" / "Sdk")
    unique: list[Path] = []
    for root in roots:
        if root not in unique:
            unique.append(root)
    return unique


def find_sdk_tools(env: Mapping[str, str] | None = None) -> SdkTools:
    roots = candidate_roots(env)
    for root in roots:
        adb = root / "platform-tools" / _exe("adb")
        if adb.is_file():
            emulator = root / "emulator" / _exe("emulator")
            return SdkTools(root, adb, emulator if emulator.is_file() else None, tuple(roots))
    path_value = (env or os.environ).get("PATH")
    adb_on_path = shutil.which("adb", path=path_value)
    emulator_on_path = shutil.which("emulator", path=path_value)
    return SdkTools(
        None,
        Path(adb_on_path) if adb_on_path else None,
        Path(emulator_on_path) if emulator_on_path else None,
        tuple(roots),
    )
