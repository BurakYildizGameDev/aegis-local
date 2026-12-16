"""wer.py guard'lı WER kayıt defteri birim testleri (sahte kayıt defteriyle)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from aegis.drivers.windows.wer import (
    LOCAL_DUMPS_ROOT,
    REG_DWORD,
    REG_EXPAND_SZ,
    REG_SZ,
    WER_KEY,
    Hive,
    WindowsRegistryGuard,
    unrestored_windows_guard,
)


class FakeRegistry:
    def __init__(self, initial: dict[tuple[Hive, str, str], tuple[Any, int]] | None = None) -> None:
        self.values: dict[tuple[Hive, str, str], tuple[Any, int]] = dict(initial or {})
        self.keys: set[tuple[Hive, str]] = {(h, p) for h, p, _ in self.values}
        self.on_set: Any = None
        self.fail_on: set[tuple[Hive, str, str | None]] = set()
        self.ops: list[tuple[Any, ...]] = []

    def key_exists(self, hive: Hive, path: str) -> bool:
        return (hive, path) in self.keys

    def get_value(self, hive: Hive, path: str, name: str) -> tuple[Any, int] | None:
        return self.values.get((hive, path, name))

    def set_value(self, hive: Hive, path: str, name: str, value: Any, reg_type: int) -> None:
        if self.on_set is not None:
            self.on_set(hive, path, name, value, reg_type)
        if (hive, path, name) in self.fail_on:
            raise OSError("set failed")
        self.keys.add((hive, path))
        self.values[(hive, path, name)] = (value, reg_type)
        self.ops.append(("set", hive, path, name, value, reg_type))

    def delete_value(self, hive: Hive, path: str, name: str) -> None:
        if (hive, path, name) in self.fail_on:
            raise OSError("delete value failed")
        self.values.pop((hive, path, name), None)
        self.ops.append(("del_val", hive, path, name))

    def delete_key(self, hive: Hive, path: str) -> None:
        if (hive, path, None) in self.fail_on:
            raise OSError("delete key failed")
        self.keys.discard((hive, path))
        self.ops.append(("del_key", hive, path))


def test_suppress_wer_ui_absent_writes_guard_before_registry_and_restores(tmp_path: Path) -> None:
    guard_path = tmp_path / "windows_state_guard.json"
    reg = FakeRegistry()
    seen_guard_on_set: list[bool] = []

    def check_guard(*args: Any) -> None:
        del args
        data = json.loads(guard_path.read_text(encoding="utf-8"))
        seen_guard_on_set.append(
            data["restored"] is False
            and any(e["name"] == "DontShowUI" and e["applied_value"] == 1 for e in data["entries"])
        )

    reg.on_set = check_guard
    guard = WindowsRegistryGuard(guard_path, backend=reg)
    guard.suppress_wer_ui()

    assert seen_guard_on_set == [True]
    assert reg.get_value("HKCU", WER_KEY, "DontShowUI") == (1, REG_DWORD)

    assert guard.restore_all() == []
    assert reg.get_value("HKCU", WER_KEY, "DontShowUI") is None
    assert not reg.key_exists("HKCU", WER_KEY)
    assert guard.data.restored is True


def test_suppress_wer_ui_restores_zero_and_skips_when_already_one(tmp_path: Path) -> None:
    reg0 = FakeRegistry({("HKCU", WER_KEY, "DontShowUI"): (0, REG_DWORD)})
    g0 = WindowsRegistryGuard(tmp_path / "g0.json", backend=reg0)
    g0.suppress_wer_ui()
    assert reg0.get_value("HKCU", WER_KEY, "DontShowUI") == (1, REG_DWORD)
    assert g0.restore_all() == []
    assert reg0.get_value("HKCU", WER_KEY, "DontShowUI") == (0, REG_DWORD)
    assert reg0.key_exists("HKCU", WER_KEY)

    reg1 = FakeRegistry({("HKCU", WER_KEY, "DontShowUI"): (1, REG_DWORD)})
    g1 = WindowsRegistryGuard(tmp_path / "g1.json", backend=reg1)
    g1.suppress_wer_ui()
    assert reg1.ops == []
    assert g1.data.entries == []


def test_restore_all_collects_errors_and_continues(tmp_path: Path) -> None:
    reg = FakeRegistry({("HKCU", WER_KEY, "DontShowUI"): (0, REG_DWORD)})
    g = WindowsRegistryGuard(tmp_path / "g.json", backend=reg)
    g.suppress_wer_ui()
    reg.fail_on.add(("HKCU", WER_KEY, "DontShowUI"))
    errs = g.restore_all()
    assert len(errs) == 1
    assert g.data.restored is False


def test_load_restore_clean_and_corrupt_guard(tmp_path: Path) -> None:
    path = tmp_path / "windows_state_guard.json"
    reg = FakeRegistry({("HKCU", WER_KEY, "DontShowUI"): ("0", REG_SZ)})
    guard = WindowsRegistryGuard(path, backend=reg)
    guard.suppress_wer_ui()
    assert not guard.is_clean()
    loaded = WindowsRegistryGuard.load(path, backend=reg)
    assert loaded.restore_all() == []
    assert loaded.is_clean()
    assert reg.get_value("HKCU", WER_KEY, "DontShowUI") == ("0", REG_SZ)
    assert not unrestored_windows_guard(path)
    path.write_text("{", encoding="utf-8")
    assert unrestored_windows_guard(path)


def test_unexpected_registry_types_are_not_modified(tmp_path: Path) -> None:
    reg = FakeRegistry({("HKCU", WER_KEY, "DontShowUI"): (b"bytes", 3)})
    guard = WindowsRegistryGuard(tmp_path / "guard.json", backend=reg)
    assert guard.suppress_wer_ui() == {
        "name": "wer_ui_suppress_skipped",
        "reason": "unexpected_type",
        "type": 3,
    }
    assert reg.values[("HKCU", WER_KEY, "DontShowUI")] == (b"bytes", 3)
    assert reg.ops == []

    key = f"{LOCAL_DUMPS_ROOT}\\demo.exe"
    reg2 = FakeRegistry({("HKLM", key, "DumpType"): ([1], 7)})
    guard2 = WindowsRegistryGuard(tmp_path / "other.json", backend=reg2)
    assert guard2.configure_local_dumps("demo.exe", tmp_path / "dumps", is_admin=True) == {
        "name": "wer_local_dumps_disabled",
        "reason": "unexpected_type",
    }
    assert reg2.values[("HKLM", key, "DumpType")] == ([1], 7)
    assert reg2.ops == []
    assert not (tmp_path / "dumps").exists()


def test_local_dumps_non_admin_and_admin_lifecycle(tmp_path: Path) -> None:
    reg = FakeRegistry()
    g = WindowsRegistryGuard(tmp_path / "guard.json", backend=reg)
    dumps_dir = tmp_path / "dumps"

    # Yönetici değilse HKLM'ye dokunmaz ve bildirim döner.
    notice = g.configure_local_dumps("demo.exe", dumps_dir, is_admin=False)
    assert notice == {"name": "wer_local_dumps_disabled", "reason": "not_admin"}
    assert reg.values == {}
    assert not dumps_dir.exists()

    # Yöneticiyse anahtarı ve değerleri yazar, teardown'da anahtarı tamamen siler.
    assert g.configure_local_dumps("demo.exe", dumps_dir, is_admin=True) is None
    assert dumps_dir.is_dir()
    subkey = f"{LOCAL_DUMPS_ROOT}\\demo.exe"
    assert reg.get_value("HKLM", subkey, "DumpFolder") == (str(dumps_dir), REG_EXPAND_SZ)
    assert reg.get_value("HKLM", subkey, "DumpCount") == (2, REG_DWORD)
    assert reg.get_value("HKLM", subkey, "DumpType") == (1, REG_DWORD)

    assert g.restore_all() == []
    assert not reg.key_exists("HKLM", subkey)
    assert not reg.key_exists("HKLM", LOCAL_DUMPS_ROOT)
    assert reg.values == {}

    # Anahtar zaten varsa özgün değerlere döner ve anahtar kalır.
    reg_existing = FakeRegistry({("HKLM", subkey, "DumpCount"): (5, REG_DWORD)})
    reg_existing.keys.add(("HKLM", LOCAL_DUMPS_ROOT))
    g2 = WindowsRegistryGuard(tmp_path / "guard2.json", backend=reg_existing)
    assert g2.configure_local_dumps("demo.exe", dumps_dir, is_admin=True) is None
    assert reg_existing.get_value("HKLM", subkey, "DumpCount") == (2, REG_DWORD)
    assert g2.restore_all() == []
    assert reg_existing.key_exists("HKLM", subkey)
    assert reg_existing.get_value("HKLM", subkey, "DumpCount") == (5, REG_DWORD)
    assert reg_existing.get_value("HKLM", subkey, "DumpType") is None
