"""Guard'lı Windows Error Reporting (WER) kayıt defteri yönetimi (W-K2, W-K4)."""

from __future__ import annotations

import importlib
import json
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field

from aegis.drivers.windows import win32

REG_SZ = 1
REG_EXPAND_SZ = 2
REG_DWORD = 4

WER_KEY = r"Software\Microsoft\Windows\Windows Error Reporting"
LOCAL_DUMPS_ROOT = r"SOFTWARE\Microsoft\Windows\Windows Error Reporting\LocalDumps"

Hive = Literal["HKCU", "HKLM"]


class RegistryBackend(Protocol):
    def key_exists(self, hive: Hive, path: str) -> bool: ...

    def get_value(self, hive: Hive, path: str, name: str) -> tuple[Any, int] | None: ...

    def set_value(self, hive: Hive, path: str, name: str, value: Any, reg_type: int) -> None: ...

    def delete_value(self, hive: Hive, path: str, name: str) -> None: ...

    def delete_key(self, hive: Hive, path: str) -> None: ...


class WinRegBackend:
    """`winreg` yalnızca Windows'ta yüklenir; Linux'ta içe aktarma hatası vermez."""

    @staticmethod
    def _winreg() -> Any:
        win32.require_windows("Kayıt defteri yalnızca Windows'ta kullanılabilir")
        return importlib.import_module("winreg")

    @classmethod
    def _root(cls, winreg: Any, hive: Hive) -> Any:
        return winreg.HKEY_CURRENT_USER if hive == "HKCU" else winreg.HKEY_LOCAL_MACHINE

    def key_exists(self, hive: Hive, path: str) -> bool:
        winreg = self._winreg()
        try:
            with winreg.OpenKey(self._root(winreg, hive), path, 0, winreg.KEY_READ):
                return True
        except FileNotFoundError:
            return False

    def get_value(self, hive: Hive, path: str, name: str) -> tuple[Any, int] | None:
        winreg = self._winreg()
        try:
            with winreg.OpenKey(self._root(winreg, hive), path, 0, winreg.KEY_READ) as key:
                value, reg_type = winreg.QueryValueEx(key, name)
                return value, int(reg_type)
        except FileNotFoundError:
            return None

    def set_value(self, hive: Hive, path: str, name: str, value: Any, reg_type: int) -> None:
        winreg = self._winreg()
        with winreg.CreateKeyEx(
            self._root(winreg, hive), path, 0, winreg.KEY_READ | winreg.KEY_SET_VALUE
        ) as key:
            winreg.SetValueEx(key, name, 0, reg_type, value)

    def delete_value(self, hive: Hive, path: str, name: str) -> None:
        winreg = self._winreg()
        try:
            with winreg.OpenKey(
                self._root(winreg, hive), path, 0, winreg.KEY_READ | winreg.KEY_SET_VALUE
            ) as key:
                winreg.DeleteValue(key, name)
        except FileNotFoundError:
            return

    def delete_key(self, hive: Hive, path: str) -> None:
        winreg = self._winreg()
        try:
            winreg.DeleteKey(self._root(winreg, hive), path)
        except FileNotFoundError:
            return


class RegGuardEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    seq: int
    kind: Literal["reg_value", "reg_key"]
    hive: Hive
    path: str
    name: str | None = None
    original_value: str | int | None = None
    original_type: int | None = None
    existed: bool = False
    applied_value: str | int | None = None
    applied_type: int | None = None
    restored: bool = False


class WindowsGuardFile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: int = 1
    entries: list[RegGuardEntry] = Field(default_factory=list)
    restored: bool = False


class WindowsRegistryGuard:
    """Her kayıt defteri değişikliğini önceden diske yazar ve ters sırada geri yükler (W-K2)."""

    def __init__(self, path: Path, backend: RegistryBackend | None = None) -> None:
        self.path = path
        self.backend: RegistryBackend = backend or WinRegBackend()
        self.data = WindowsGuardFile()

    @classmethod
    def load(cls, path: Path, backend: RegistryBackend | None = None) -> WindowsRegistryGuard:
        guard = cls(path, backend)
        guard.data = WindowsGuardFile.model_validate_json(path.read_text(encoding="utf-8"))
        return guard

    def suppress_wer_ui(self) -> dict[str, Any] | None:
        """`HKCU\\...\\Windows Error Reporting\\DontShowUI=1` değerini guard'lı ayarlar."""
        current = self.backend.get_value("HKCU", WER_KEY, "DontShowUI")
        if current == (1, REG_DWORD):
            return None
        if current is not None and current[1] not in {REG_SZ, REG_EXPAND_SZ, REG_DWORD}:
            return {"name": "wer_ui_suppress_skipped", "reason": "unexpected_type", "type": int(current[1])}
        if not self.backend.key_exists("HKCU", WER_KEY):
            self._record(
                RegGuardEntry(
                    seq=len(self.data.entries) + 1,
                    kind="reg_key",
                    hive="HKCU",
                    path=WER_KEY,
                    existed=False,
                )
            )
        orig_val, orig_type = (current[0], current[1]) if current is not None else (None, None)
        self._record(
            RegGuardEntry(
                seq=len(self.data.entries) + 1,
                kind="reg_value",
                hive="HKCU",
                path=WER_KEY,
                name="DontShowUI",
                original_value=orig_val,
                original_type=orig_type,
                existed=current is not None,
                applied_value=1,
                applied_type=REG_DWORD,
            )
        )
        self.backend.set_value("HKCU", WER_KEY, "DontShowUI", 1, REG_DWORD)
        return None

    def configure_local_dumps(
        self, exe_name: str, dumps_dir: Path, *, is_admin: bool
    ) -> dict[str, Any] | None:
        """Yalnızca yönetici yetkisi varsa `HKLM\\...\\LocalDumps\\<exe>` yazar (W-K4)."""
        if not exe_name or "/" in exe_name or "\\" in exe_name or ".." in exe_name:
            raise ValueError(f"Geçersiz exe adı: {exe_name!r}")
        if not is_admin:
            return {"name": "wer_local_dumps_disabled", "reason": "not_admin"}
        subkey = f"{LOCAL_DUMPS_ROOT}\\{exe_name}"
        desired: tuple[tuple[str, str | int, int], ...] = (
            ("DumpFolder", str(dumps_dir), REG_EXPAND_SZ),
            ("DumpCount", 2, REG_DWORD),
            ("DumpType", 1, REG_DWORD),
        )
        for name, _, _ in desired:
            current = self.backend.get_value("HKLM", subkey, name)
            if current is not None and current[1] not in {REG_SZ, REG_EXPAND_SZ, REG_DWORD}:
                return {"name": "wer_local_dumps_disabled", "reason": "unexpected_type"}
        dumps_dir.mkdir(parents=True, exist_ok=True)
        try:
            if not self.backend.key_exists("HKLM", LOCAL_DUMPS_ROOT):
                self._record(
                    RegGuardEntry(
                        seq=len(self.data.entries) + 1,
                        kind="reg_key",
                        hive="HKLM",
                        path=LOCAL_DUMPS_ROOT,
                        existed=False,
                    )
                )
            if not self.backend.key_exists("HKLM", subkey):
                self._record(
                    RegGuardEntry(
                        seq=len(self.data.entries) + 1,
                        kind="reg_key",
                        hive="HKLM",
                        path=subkey,
                        existed=False,
                    )
                )
            for name, val, reg_type in desired:
                current = self.backend.get_value("HKLM", subkey, name)
                orig_val, orig_type = (current[0], current[1]) if current is not None else (None, None)
                self._record(
                    RegGuardEntry(
                        seq=len(self.data.entries) + 1,
                        kind="reg_value",
                        hive="HKLM",
                        path=subkey,
                        name=name,
                        original_value=orig_val,
                        original_type=orig_type,
                        existed=current is not None,
                        applied_value=val,
                        applied_type=reg_type,
                    )
                )
                self.backend.set_value("HKLM", subkey, name, val, reg_type)
        except OSError as exc:
            self._restore_entries(lambda entry: entry.hive == "HKLM")
            return {"name": "wer_local_dumps_disabled", "reason": str(exc)[:200]}
        return None

    def restore_all(self) -> list[str]:
        """Değişiklikleri ters sırada geri yükler; hata olsa da devam eder ve hataları döndürür."""
        errors = self._restore_entries(lambda _entry: True)
        self.data.restored = not errors
        self._save()
        return errors

    def is_clean(self) -> bool:
        for entry in self.data.entries:
            if entry.kind == "reg_value":
                assert entry.name is not None
                current = self.backend.get_value(entry.hive, entry.path, entry.name)
                original = (
                    (entry.original_value, entry.original_type)
                    if entry.existed and entry.original_type is not None
                    else None
                )
                if current != original:
                    return False
            elif not entry.existed and self.backend.key_exists(entry.hive, entry.path):
                return False
        return True

    def _restore_entries(self, predicate: Callable[[RegGuardEntry], bool]) -> list[str]:
        errors: list[str] = []
        for entry in reversed(self.data.entries):
            if entry.restored or not predicate(entry):
                continue
            try:
                if entry.kind == "reg_value":
                    assert entry.name is not None
                    if entry.existed and entry.original_value is not None and entry.original_type is not None:
                        self.backend.set_value(
                            entry.hive, entry.path, entry.name, entry.original_value, entry.original_type
                        )
                    else:
                        self.backend.delete_value(entry.hive, entry.path, entry.name)
                else:
                    if not entry.existed:
                        self.backend.delete_key(entry.hive, entry.path)
            except Exception as exc:
                errors.append(f"{entry.hive}\\{entry.path}: {exc}")
                continue
            entry.restored = True
            self._save()
        return errors

    def _record(self, entry: RegGuardEntry) -> None:
        self.data.entries.append(entry)
        self.data.restored = False
        self._save()

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".json.tmp")
        with tmp.open("w", encoding="utf-8", newline="\n") as fh:
            fh.write(self.data.model_dump_json(indent=2) + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, self.path)


def unrestored_windows_guard(path: Path) -> bool:
    """Önceki Windows koşusunun kayıt defteri ayarları geri yüklenmemiş mi?"""
    if not path.is_file():
        return False
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return True
    return isinstance(data, dict) and bool(data.get("entries")) and not data.get("restored", False)
