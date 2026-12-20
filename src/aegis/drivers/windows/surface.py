"""Windows kayıt defteri giriş noktası keşfi ve açma komutu çözümleyici (W8, ADR 0046).

Yalnızca salt okunur çalışır (`KEY_READ | KEY_WOW64_64KEY`); kayıt defterine asla yazmaz.
Linux'ta da içe aktarılabilir ve saf Python komut çözümleyicisi tüm platformlarda aynı sonucu verir.
"""

from __future__ import annotations

import importlib
import ntpath
import os
import re
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from itertools import count
from pathlib import Path
from typing import Any, Literal, Protocol

from aegis.core.models import EntryPoints
from aegis.drivers.windows import win32

Hive = Literal["HKCU", "HKLM"]
_HIVES: tuple[Hive, Hive] = ("HKCU", "HKLM")

CLASSES_PATH = r"Software\Classes"
MAX_SUBKEYS = 20_000
MAX_SECONDS = 3.0

_PLACEHOLDER_RE = re.compile(r'"%[1Ll*]"|%[1Ll*]')


@dataclass(frozen=True)
class OpenCommand:
    """Kayıt defterindeki `shell\\open\\command` şablonunun çözümlenmiş biçimi."""

    exe: str  # şablondaki ikili (tırnaksız)
    args: tuple[str, ...]  # şablon argümanları (%1 vb. yer tutucular dahil)


class ClassesReader(Protocol):
    """`Software\\Classes` altını salt okunur okuyan arka uç arayüzü."""

    def subkeys(self, hive: Hive, path: str) -> list[str]: ...

    def default_value(self, hive: Hive, path: str) -> str | None: ...

    def value(self, hive: Hive, path: str, name: str) -> str | None: ...


class WinClassesReader:
    """`winreg` tabanlı salt okunur `ClassesReader`; Windows dışında her şey boş döner."""

    @staticmethod
    def _open_key(hive: Hive, path: str) -> tuple[Any, Any] | None:
        if not win32.IS_WINDOWS:
            return None
        winreg = importlib.import_module("winreg")
        root = winreg.HKEY_CURRENT_USER if hive == "HKCU" else winreg.HKEY_LOCAL_MACHINE
        try:
            return winreg, winreg.OpenKey(root, path, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY)
        except OSError:
            return None

    def _enum(self, hive: Hive, path: str, enum_attr: str) -> list[str]:
        opened = self._open_key(hive, path)
        if opened is None:
            return []
        winreg, handle = opened
        out: list[str] = []
        with handle:
            fn = getattr(winreg, enum_attr)
            for idx in count():
                try:
                    item = fn(handle, idx)
                except OSError:
                    break
                out.append(str(item[0] if isinstance(item, tuple) else item))
        return out

    def subkeys(self, hive: Hive, path: str) -> list[str]:
        return self._enum(hive, path, "EnumKey")

    def default_value(self, hive: Hive, path: str) -> str | None:
        return self.value(hive, path, "")

    def value(self, hive: Hive, path: str, name: str) -> str | None:
        opened = self._open_key(hive, path)
        if opened is None:
            return None
        winreg, handle = opened
        try:
            with handle:
                raw, _ = winreg.QueryValueEx(handle, name)
        except OSError:
            return None
        if isinstance(raw, str):
            return raw
        return "" if raw is None and name != "" else None

    def value_names(self, hive: Hive, path: str) -> list[str]:
        return self._enum(hive, path, "EnumValue")


def _expand_env_vars(text: str, env: Mapping[str, str] | None = None) -> str:
    """Yalnız `%AD%` biçimindeki ortam değişkenlerini genişletir; bilinmeyen değişken olduğu gibi kalır."""
    if "%" not in text:
        return text
    env_map = os.environ if env is None else env
    env_fold = {key.casefold(): val for key, val in env_map.items()}
    out: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        if text[i] == "%":
            end = text.find("%", i + 1)
            if end > i + 1:
                candidate = text[i + 1 : end]
                replacement = env_fold.get(candidate.casefold())
                if replacement is not None:
                    out.append(replacement)
                    i = end + 1
                    continue
        out.append(text[i])
        i += 1
    return "".join(out)


def _split_windows_command(cmdline: str) -> list[str] | None:
    """Windows `CommandLineToArgvW` kurallarıyla komut satırını böler; boş veya bozuksa `None`."""
    if "\x00" in cmdline:
        return None
    n = len(cmdline)
    i = 0
    while i < n and cmdline[i] in " \t":
        i += 1
    if i >= n:
        return None

    # argv[0]: CommandLineToArgvW'de ters bölü kaçış sayılmaz; tırnak açıldıysa kapanmalıdır.
    exe_chars: list[str] = []
    if cmdline[i] == '"':
        i += 1
        while i < n and cmdline[i] != '"':
            exe_chars.append(cmdline[i])
            i += 1
        if i >= n:
            return None
        i += 1
    else:
        while i < n and cmdline[i] not in " \t":
            if cmdline[i] == '"':
                return None
            exe_chars.append(cmdline[i])
            i += 1
    exe = "".join(exe_chars)
    if not exe:
        return None

    argv: list[str] = [exe]
    while i < n:
        while i < n and cmdline[i] in " \t":
            i += 1
        if i >= n:
            break
        buf: list[str] = []
        in_quotes = False
        while i < n:
            ch = cmdline[i]
            if ch in " \t" and not in_quotes:
                break
            if ch == "\\":
                bs_count = 0
                while i < n and cmdline[i] == "\\":
                    bs_count += 1
                    i += 1
                if i < n and cmdline[i] == '"':
                    buf.append("\\" * (bs_count // 2))
                    if bs_count % 2 == 1:
                        buf.append('"')
                        i += 1
                    elif in_quotes and i + 1 < n and cmdline[i + 1] == '"':
                        buf.append('"')
                        i += 2
                    else:
                        in_quotes = not in_quotes
                        i += 1
                else:
                    buf.append("\\" * bs_count)
            elif ch == '"':
                if in_quotes and i + 1 < n and cmdline[i + 1] == '"':
                    buf.append('"')
                    i += 2
                else:
                    in_quotes = not in_quotes
                    i += 1
            else:
                buf.append(ch)
                i += 1
        if in_quotes:
            return None
        argv.append("".join(buf))
    return argv


def parse_command(template: str, *, env: Mapping[str, str] | None = None) -> OpenCommand | None:
    """Açma komutu şablonunu ikili ve argümanlarına ayırır; boş veya bozuksa `None`."""
    if not template or not template.strip():
        return None
    expanded = _expand_env_vars(template, env=env)
    parts = _split_windows_command(expanded)
    if not parts:
        return None
    return OpenCommand(exe=parts[0], args=tuple(parts[1:]))


def expand_command(cmd: OpenCommand, value: str) -> tuple[str, ...]:
    """Komut şablonundaki yer tutucuları (`%1`, `%L`, `%l`, `\"%1\"`, `%*`) değerle değiştirir.

    Hiç yer tutucu yoksa değer sona eklenir; dönen demetin ilk öğesi `cmd.exe`'dir.
    """
    replaced = False

    def _sub(_match: re.Match[str]) -> str:
        nonlocal replaced
        replaced = True
        return value

    expanded_args = [_PLACEHOLDER_RE.sub(_sub, arg) for arg in cmd.args]
    if not replaced:
        expanded_args.append(value)
    return (cmd.exe, *expanded_args)


def _norm_exe(path: str | Path) -> str:
    return ntpath.normcase(ntpath.normpath(str(path)))


def _value_names(backend: ClassesReader, hive: Hive, path: str) -> list[str]:
    getter = getattr(backend, "value_names", None)
    if callable(getter):
        return [str(item) for item in getter(hive, path)]
    return []


def extension_progids(backend: ClassesReader, ext: str) -> list[str]:
    """Bir uzantının `HKCU`/`HKLM` kayıt defterindeki ilişkili ProgID adlarını döndürür."""
    out: list[str] = []
    seen: set[str] = set()

    def _add(raw: str | None) -> None:
        if not raw:
            return
        cleaned = raw.strip()
        if not cleaned or "\\" in cleaned or "/" in cleaned or ".." in cleaned:
            return
        folded = cleaned.casefold()
        if folded not in seen:
            seen.add(folded)
            out.append(cleaned)

    for hive in _HIVES:
        ext_path = f"{CLASSES_PATH}\\{ext}"
        _add(backend.default_value(hive, ext_path))
        for name in _value_names(backend, hive, f"{ext_path}\\OpenWithProgids"):
            _add(name)
    return out


def discover(
    backend: ClassesReader,
    exe: Path | None,
    package_family: str | None,
    *,
    max_subkeys: int = MAX_SUBKEYS,
    max_seconds: float = MAX_SECONDS,
    monotonic: Callable[[], float] = time.monotonic,
    env: Mapping[str, str] | None = None,
) -> EntryPoints:
    """`HKCU` ve `HKLM\\Software\\Classes` altındaki hedef ikiliye bağlı şema ve uzantıları bulur."""
    if package_family or exe is None:
        return EntryPoints()

    target_norm = _norm_exe(exe)
    started = monotonic()
    visited = 0

    schemes: set[str] = set()
    file_types: set[str] = set()
    commands: dict[str, str] = {}
    hkcu_scheme_cmds: set[str] = set()
    progid_cache: dict[str, str | None] = {}

    def _matches_target(template: str | None) -> bool:
        if not template:
            return False
        parsed = parse_command(template, env=env)
        if parsed is None:
            return False
        return _norm_exe(parsed.exe) == target_norm

    def _progid_command(progid: str) -> str | None:
        key = progid.casefold()
        if key in progid_cache:
            return progid_cache[key]
        cmd_path = f"{CLASSES_PATH}\\{progid}\\shell\\open\\command"
        tpl = backend.default_value("HKCU", cmd_path)
        if tpl is None:
            tpl = backend.default_value("HKLM", cmd_path)
        progid_cache[key] = tpl
        return tpl

    def _budget_exceeded() -> bool:
        return visited >= max_subkeys or (monotonic() - started) >= max_seconds

    for hive in _HIVES:
        if _budget_exceeded():
            break
        for name in backend.subkeys(hive, CLASSES_PATH):
            if _budget_exceeded():
                break
            visited += 1
            if not name:
                continue
            sub_path = f"{CLASSES_PATH}\\{name}"

            if name.startswith("."):
                ext = name.lower()
                if len(name) < 2 or ext in commands:
                    continue
                matched_tpl = backend.default_value(hive, f"{sub_path}\\shell\\open\\command")
                if not _matches_target(matched_tpl):
                    matched_tpl = None
                    ow_names = _value_names(backend, hive, f"{sub_path}\\OpenWithProgids")
                    for cand in [backend.default_value(hive, sub_path) or "", *ow_names]:
                        cleaned = cand.strip()
                        if cleaned:
                            candidate = _progid_command(cleaned)
                            if _matches_target(candidate):
                                matched_tpl = candidate
                                break
                if matched_tpl is not None:
                    file_types.add(ext)
                    commands[ext] = matched_tpl
                continue

            scheme = name.lower()
            if hive == "HKLM" and scheme in hkcu_scheme_cmds:
                continue
            if backend.value(hive, sub_path, "URL Protocol") is None:
                continue
            cmd_tpl = backend.default_value(hive, f"{sub_path}\\shell\\open\\command")
            if hive == "HKCU" and cmd_tpl is not None:
                hkcu_scheme_cmds.add(scheme)
            if _matches_target(cmd_tpl):
                assert cmd_tpl is not None
                schemes.add(scheme)
                commands.setdefault(scheme, cmd_tpl)

    return EntryPoints(
        schemes=tuple(sorted(schemes)),
        file_types=tuple(sorted(file_types)),
        commands=commands,
    )
