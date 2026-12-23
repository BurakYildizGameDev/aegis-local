"""Guard'lı Windows Error Reporting (WER) kayıt defteri yönetimi (W-K2, W-K4)."""

from __future__ import annotations

import importlib
import json
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field

from aegis.core.rundir import RunDir
from aegis.drivers.windows import win32
from aegis.drivers.windows.package_record import pending_package

REG_NONE = 0
REG_SZ = 1
REG_EXPAND_SZ = 2
REG_BINARY = 3
REG_DWORD = 4
REG_MULTI_SZ = 7
REG_QWORD = 11

MAX_TREE_DEPTH = 8
MAX_TREE_VALUES = 2000


class TreeTooLarge(Exception):
    """Alt ağaç sınırları aşıyor; kesik kopya geri yüklenemeyeceği için guard'a yazılmaz."""


WER_KEY = r"Software\Microsoft\Windows\Windows Error Reporting"
LOCAL_DUMPS_ROOT = r"SOFTWARE\Microsoft\Windows\Windows Error Reporting\LocalDumps"
THEME_KEY = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
THEME_VALUE = "AppsUseLightTheme"

Hive = Literal["HKCU", "HKLM"]


class RegistryBackend(Protocol):
    def key_exists(self, hive: Hive, path: str) -> bool: ...

    def get_value(self, hive: Hive, path: str, name: str) -> tuple[Any, int] | None: ...

    def set_value(self, hive: Hive, path: str, name: str, value: Any, reg_type: int) -> None: ...

    def delete_value(self, hive: Hive, path: str, name: str) -> None: ...

    def delete_key(self, hive: Hive, path: str) -> None: ...

    def export_tree(self, hive: Hive, path: str) -> dict[str, Any] | None: ...

    def import_tree(self, hive: Hive, path: str, tree: dict[str, Any] | None) -> None: ...


def _encode_reg_value(value: Any, reg_type: int) -> Any:
    """Kayıt defteri değerini JSON'a uygun biçime dönüştürür (`REG_BINARY` → hex dizge)."""
    del reg_type
    if isinstance(value, bytes | bytearray | memoryview):
        return bytes(value).hex()
    if isinstance(value, tuple):
        return list(value)
    return value


_NON_BINARY_TYPES = frozenset({REG_SZ, REG_EXPAND_SZ, REG_DWORD, REG_MULTI_SZ, REG_QWORD})


def _decode_reg_value(value: Any, reg_type: int) -> Any:
    """JSON'da saklanan değeri `winreg.SetValueEx` için geri dönüştürür."""
    if isinstance(value, str) and reg_type not in _NON_BINARY_TYPES:
        return bytes.fromhex(value)
    return value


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

    def export_tree(self, hive: Hive, path: str) -> dict[str, Any] | None:
        winreg = self._winreg()
        root = self._root(winreg, hive)
        remaining = [MAX_TREE_VALUES]
        truncated = [False]

        def _read(sub_path: str, depth: int) -> dict[str, Any] | None:
            values: dict[str, list[Any]] = {}
            sub_names: list[str] = []
            try:
                with winreg.OpenKey(root, sub_path, 0, winreg.KEY_READ) as key:
                    val_idx = 0
                    while True:
                        try:
                            name, raw_val, reg_type = winreg.EnumValue(key, val_idx)
                        except OSError:
                            break
                        if remaining[0] <= 0:
                            truncated[0] = True
                            break
                        val_idx += 1
                        rt = int(reg_type)
                        values[str(name)] = [_encode_reg_value(raw_val, rt), rt]
                        remaining[0] -= 1
                    key_idx = 0
                    while True:
                        try:
                            sub_names.append(str(winreg.EnumKey(key, key_idx)))
                        except OSError:
                            break
                        key_idx += 1
                    if sub_names and depth >= MAX_TREE_DEPTH:
                        truncated[0] = True
                        sub_names = []
            except FileNotFoundError:
                return None
            keys: dict[str, dict[str, Any]] = {}
            for sub in sorted(sub_names):
                child = _read(f"{sub_path}\\{sub}", depth + 1)
                if child is not None:
                    keys[sub] = child
            return {"values": values, "keys": keys}

        tree = _read(path, 0)
        if truncated[0]:
            # Kesik ağaç geri yüklenirse eksik kalan değer ve anahtarlar silinir: kaydedilmez (ADR 0046).
            raise TreeTooLarge(
                f"{hive}\\{path}: {MAX_TREE_VALUES} değer ya da {MAX_TREE_DEPTH} derinlik sınırı aşıldı"
            )
        return tree

    def _delete_tree(self, winreg: Any, root: Any, path: str) -> None:
        sub_names: list[str] = []
        try:
            with winreg.OpenKey(root, path, 0, winreg.KEY_READ) as key:
                idx = 0
                while True:
                    try:
                        sub_names.append(str(winreg.EnumKey(key, idx)))
                    except OSError:
                        break
                    idx += 1
        except FileNotFoundError:
            return
        for sub in sub_names:
            self._delete_tree(winreg, root, f"{path}\\{sub}")
        try:
            winreg.DeleteKey(root, path)
        except FileNotFoundError:
            return

    def _write_tree(self, winreg: Any, root: Any, path: str, tree: dict[str, Any]) -> None:
        with winreg.CreateKeyEx(root, path, 0, winreg.KEY_READ | winreg.KEY_SET_VALUE) as key:
            for name, pair in tree.get("values", {}).items():
                raw_val, reg_type = pair[0], int(pair[1])
                winreg.SetValueEx(key, name, 0, reg_type, _decode_reg_value(raw_val, reg_type))
        for sub, subtree in tree.get("keys", {}).items():
            if isinstance(subtree, dict):
                self._write_tree(winreg, root, f"{path}\\{sub}", subtree)

    def import_tree(self, hive: Hive, path: str, tree: dict[str, Any] | None) -> None:
        winreg = self._winreg()
        root = self._root(winreg, hive)
        self._delete_tree(winreg, root, path)
        if tree is not None:
            self._write_tree(winreg, root, path, tree)


class RegGuardEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    seq: int
    kind: Literal["reg_value", "reg_key", "reg_tree"]
    hive: Hive
    path: str
    name: str | None = None
    original_value: str | int | None = None
    original_type: int | None = None
    original_tree: dict[str, Any] | None = None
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

    def set_value(self, hive: Hive, path: str, name: str, value: str | int, reg_type: int) -> None:
        """Kayıt defteri değerini guard'lı yazar; aynı değer için ilk özgün kayıt korunur."""
        if not self._has_active_value_entry(hive, path, name):
            current = self.backend.get_value(hive, path, name)
            if not self.backend.key_exists(hive, path):
                self._record(
                    RegGuardEntry(
                        seq=len(self.data.entries) + 1,
                        kind="reg_key",
                        hive=hive,
                        path=path,
                        existed=False,
                    )
                )
            orig_val, orig_type = (current[0], current[1]) if current is not None else (None, None)
            self._record(
                RegGuardEntry(
                    seq=len(self.data.entries) + 1,
                    kind="reg_value",
                    hive=hive,
                    path=path,
                    name=name,
                    original_value=orig_val,
                    original_type=orig_type,
                    existed=current is not None,
                    applied_value=value,
                    applied_type=reg_type,
                )
            )
        self.backend.set_value(hive, path, name, value, reg_type)

    def _has_active_value_entry(self, hive: Hive, path: str, name: str) -> bool:
        path_fold = path.casefold()
        name_fold = name.casefold()
        return any(
            entry.kind == "reg_value"
            and not entry.restored
            and entry.hive == hive
            and entry.path.casefold() == path_fold
            and entry.name is not None
            and entry.name.casefold() == name_fold
            for entry in self.data.entries
        )

    def suppress_wer_ui(self) -> dict[str, Any] | None:
        """`HKCU\\...\\Windows Error Reporting\\DontShowUI=1` değerini guard'lı ayarlar."""
        current = self.backend.get_value("HKCU", WER_KEY, "DontShowUI")
        if current == (1, REG_DWORD):
            return None
        if current is not None and current[1] not in {REG_SZ, REG_EXPAND_SZ, REG_DWORD}:
            return {"name": "wer_ui_suppress_skipped", "reason": "unexpected_type", "type": int(current[1])}
        self.set_value("HKCU", WER_KEY, "DontShowUI", 1, REG_DWORD)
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

    def snapshot_tree(self, hive: Hive, path: str) -> dict[str, Any] | None:
        """Kayıt defteri alt ağacını değişiklikten önce guard dosyasına yazar ve döndürür."""
        tree = self.backend.export_tree(hive, path)
        self._record(
            RegGuardEntry(
                seq=len(self.data.entries) + 1,
                kind="reg_tree",
                hive=hive,
                path=path,
                original_tree=tree,
                existed=tree is not None,
            )
        )
        return tree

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
            elif entry.kind == "reg_tree":
                removed = entry.restored and self.backend.export_tree(entry.hive, entry.path) is None
                if not removed and not self._tree_matches(entry):  # removed: uygulama sonradan kaldırıldı
                    return False
            elif not entry.existed and self.backend.key_exists(entry.hive, entry.path):
                return False
        return True

    def _tree_matches(self, entry: RegGuardEntry) -> bool:
        """Alt ağaç kaydedildiği gibi mi? Sınırları aşacak kadar büyümüşse değişmiş sayılır."""
        try:
            return self.backend.export_tree(entry.hive, entry.path) == entry.original_tree
        except TreeTooLarge:
            return False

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
                elif entry.kind == "reg_tree":
                    if not self._tree_matches(entry):
                        self.backend.import_tree(entry.hive, entry.path, entry.original_tree)
                elif not entry.existed:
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


class GuardThemeSetter:
    """Uygulama temasını (`AppsUseLightTheme`) guard üzerinden okuyup yazar (ADR 0046 §4)."""

    def __init__(
        self,
        guard: WindowsRegistryGuard,
        backend: RegistryBackend | None = None,
    ) -> None:
        self.guard = guard
        self._backend = backend

    def _read_backend(self) -> RegistryBackend | None:
        if self._backend is not None:
            return self._backend
        backend: RegistryBackend | None = getattr(self.guard, "backend", None)
        return backend

    def get(self) -> int | None:
        backend = self._read_backend()
        if backend is None:
            return None
        current = backend.get_value("HKCU", THEME_KEY, THEME_VALUE)
        if current is None:
            return 1
        value, reg_type = current
        if reg_type != REG_DWORD or not isinstance(value, int):
            return None
        return int(value)

    def set(self, value: int) -> None:
        self.guard.set_value("HKCU", THEME_KEY, THEME_VALUE, int(value), REG_DWORD)


def unrestored_windows_guard(path: Path) -> bool:
    """Önceki Windows koşusunun kayıt defteri ayarları geri yüklenmemiş mi?"""
    if not path.is_file():
        return False
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return True
    return isinstance(data, dict) and bool(data.get("entries")) and not data.get("restored", False)


def unrestored_windows_run(run_dir: Path) -> bool:
    """Koşudan kalan kayıt defteri değişikliği ya da kaldırılmamış paket (W11) var mı?"""
    run = RunDir(run_dir)
    return unrestored_windows_guard(run.windows_guard_path) or pending_package(run.package_record_path)
