"""wer.py guard'lı WER kayıt defteri birim testleri (sahte kayıt defteriyle)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from aegis.drivers.windows.wer import (
    LOCAL_DUMPS_ROOT,
    REG_BINARY,
    REG_DWORD,
    REG_EXPAND_SZ,
    REG_SZ,
    THEME_KEY,
    THEME_VALUE,
    WER_KEY,
    GuardThemeSetter,
    Hive,
    TreeTooLarge,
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

    def export_tree(self, hive: Hive, path: str) -> dict[str, Any] | None:
        if (hive, path) not in self.keys:
            return None

        def _build(cur: str) -> dict[str, Any]:
            values: dict[str, list[Any]] = {}
            for (h, p, name), (val, reg_type) in sorted(self.values.items()):
                if h == hive and p == cur:
                    encoded = val.hex() if isinstance(val, bytes) else val
                    values[name] = [encoded, reg_type]
            prefix = cur + "\\"
            subs = sorted(
                {
                    p[len(prefix) :]
                    for h, p in self.keys
                    if h == hive and p.startswith(prefix) and "\\" not in p[len(prefix) :]
                }
            )
            return {"values": values, "keys": {sub: _build(f"{cur}\\{sub}") for sub in subs}}

        return _build(path)

    def import_tree(self, hive: Hive, path: str, tree: dict[str, Any] | None) -> None:
        if (hive, path, None) in self.fail_on:
            raise OSError("import tree failed")
        self.ops.append(("import_tree", hive, path, tree))
        prefix = path + "\\"
        self.keys = {(h, p) for h, p in self.keys if not (h == hive and (p == path or p.startswith(prefix)))}
        self.values = {
            k: v
            for k, v in self.values.items()
            if not (k[0] == hive and (k[1] == path or k[1].startswith(prefix)))
        }
        if tree is None:
            return

        def _write(cur: str, node: dict[str, Any]) -> None:
            self.keys.add((hive, cur))
            for name, pair in node.get("values", {}).items():
                raw_val, reg_type = pair[0], int(pair[1])
                decoded = (
                    bytes.fromhex(raw_val) if reg_type == REG_BINARY and isinstance(raw_val, str) else raw_val
                )
                self.values[(hive, cur, name)] = (decoded, reg_type)
            for sub, child in node.get("keys", {}).items():
                _write(f"{cur}\\{sub}", child)

        _write(path, tree)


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


def test_snapshot_tree_absent_key_created_then_deleted_on_restore(tmp_path: Path) -> None:
    guard_path = tmp_path / "windows_state_guard.json"
    reg = FakeRegistry()
    guard = WindowsRegistryGuard(guard_path, backend=reg)
    key = r"Software\Classes\aegisnotes"

    # Guard dosyası değişiklikten önce diske yazılır.
    assert guard.snapshot_tree("HKCU", key) is None
    disk = json.loads(guard_path.read_text(encoding="utf-8"))
    assert disk["restored"] is False
    assert disk["entries"][0]["kind"] == "reg_tree"
    assert disk["entries"][0]["original_tree"] is None
    assert disk["entries"][0]["existed"] is False

    # Koşu sırasında uygulama alt anahtarlarla birlikte anahtarı oluşturur.
    reg.set_value("HKCU", key, "URL Protocol", "", REG_SZ)
    reg.set_value("HKCU", rf"{key}\shell\open\command", "", r'"C:\app.exe" "%1"', REG_SZ)
    assert not guard.is_clean()

    # Geri yükleme sonradan oluşan ağacı tamamen siler.
    assert guard.restore_all() == []
    assert not reg.key_exists("HKCU", key)
    assert not reg.key_exists("HKCU", rf"{key}\shell\open\command")
    assert guard.is_clean()
    assert guard.data.restored is True


def test_snapshot_tree_modified_is_restored_via_loaded_guard(tmp_path: Path) -> None:
    guard_path = tmp_path / "windows_state_guard.json"
    key = r"Software\Classes\aegisnotes"
    cmd_key = rf"{key}\shell\open\command"
    reg = FakeRegistry(
        {
            ("HKCU", key, "URL Protocol"): ("", REG_SZ),
            ("HKCU", key, "RawBlob"): (b"\xde\xad\xbe\xef", REG_BINARY),
            ("HKCU", cmd_key, ""): (r'"C:\app.exe" "%1"', REG_SZ),
        }
    )
    reg.keys.update({("HKCU", rf"{key}\shell"), ("HKCU", rf"{key}\shell\open")})

    guard = WindowsRegistryGuard(guard_path, backend=reg)
    snap = guard.snapshot_tree("HKCU", key)
    assert snap is not None
    assert snap["values"]["RawBlob"] == ["deadbeef", REG_BINARY]

    # Değişiklikten önce guard dosyasının diske yazıldığını doğrula.
    assert guard_path.is_file()
    disk = json.loads(guard_path.read_text(encoding="utf-8"))
    assert disk["entries"][0]["original_tree"]["values"]["RawBlob"] == ["deadbeef", REG_BINARY]

    # Uygulama komutu bozar ve yeni bir alt anahtar ekler.
    reg.set_value("HKCU", cmd_key, "", r'"C:\evil.exe" "%1"', REG_SZ)
    reg.set_value("HKCU", rf"{key}\extra", "k", "v", REG_SZ)
    assert not guard.is_clean()

    # `aegis doctor --restore` yolu gibi diskten yeniden yükleyip geri yükle.
    loaded = WindowsRegistryGuard.load(guard_path, backend=reg)
    assert not loaded.is_clean()
    assert loaded.restore_all() == []
    assert loaded.is_clean()
    assert reg.get_value("HKCU", cmd_key, "") == (r'"C:\app.exe" "%1"', REG_SZ)
    assert reg.get_value("HKCU", key, "RawBlob") == (b"\xde\xad\xbe\xef", REG_BINARY)
    assert not reg.key_exists("HKCU", rf"{key}\extra")


def test_snapshot_tree_unchanged_is_not_touched(tmp_path: Path) -> None:
    key = r"Software\Classes\.aegisnote"
    reg = FakeRegistry({("HKCU", key, ""): ("AegisNotes.File", REG_SZ)})
    guard = WindowsRegistryGuard(tmp_path / "guard.json", backend=reg)

    guard.snapshot_tree("HKCU", key)
    guard.snapshot_tree("HKCU", r"Software\Classes\never_existed")
    assert guard.is_clean()

    reg.ops.clear()
    assert guard.restore_all() == []
    assert reg.ops == []
    assert guard.is_clean()
    assert guard.data.restored is True


class _OversizedRegistry(FakeRegistry):
    """Belirli bir yolu sınırı aşan ağaç olarak bildiren sahte kayıt defteri."""

    def __init__(self, values: dict[tuple[str, str, str], tuple[Any, int]], oversized: set[str]) -> None:
        super().__init__(values)
        self.oversized = oversized

    def export_tree(self, hive: Hive, path: str) -> dict[str, Any] | None:
        if path in self.oversized:
            raise TreeTooLarge(path)
        return super().export_tree(hive, path)


def test_snapshot_tree_refuses_oversized_tree_and_records_nothing(tmp_path: Path) -> None:
    key = r"Software\Classes\huge"
    reg = _OversizedRegistry({("HKCU", key, ""): ("x", REG_SZ)}, {key})
    guard = WindowsRegistryGuard(tmp_path / "guard.json", backend=reg)

    try:
        guard.snapshot_tree("HKCU", key)
    except TreeTooLarge:
        pass
    else:
        raise AssertionError("kesik ağaç kaydedilmemeli")
    assert guard.data.entries == []
    reg.ops.clear()
    assert guard.restore_all() == []
    assert reg.ops == []


def test_tree_grown_past_limits_counts_as_changed_and_is_restored(tmp_path: Path) -> None:
    key = r"Software\Classes\.aegisnote"
    reg = _OversizedRegistry({("HKCU", key, ""): ("AegisNotes.File", REG_SZ)}, set())
    guard = WindowsRegistryGuard(tmp_path / "guard.json", backend=reg)
    original = guard.snapshot_tree("HKCU", key)

    reg.oversized.add(key)
    assert not guard.is_clean()
    restored: list[Any] = []
    reg.import_tree = lambda hive, path, tree: restored.append((hive, path, tree))  # type: ignore[method-assign]
    assert guard.restore_all() == []
    assert restored == [("HKCU", key, original)]


def test_set_value_absent_key_writes_guard_before_change_and_restores(tmp_path: Path) -> None:
    guard_path = tmp_path / "windows_state_guard.json"
    reg = FakeRegistry()
    seen_on_disk: list[tuple[int, bool]] = []

    def check_guard(*args: Any) -> None:
        del args
        data = json.loads(guard_path.read_text(encoding="utf-8"))
        seen_on_disk.append((len(data["entries"]), data["restored"]))

    reg.on_set = check_guard
    guard = WindowsRegistryGuard(guard_path, backend=reg)
    guard.set_value("HKCU", THEME_KEY, THEME_VALUE, 0, REG_DWORD)

    assert seen_on_disk == [(2, False)]
    assert [e.kind for e in guard.data.entries] == ["reg_key", "reg_value"]
    assert reg.get_value("HKCU", THEME_KEY, THEME_VALUE) == (0, REG_DWORD)

    # Aynı değer için ikinci çağrıda yeni guard girdisi eklenmez; yalnızca değer yazılır.
    guard.set_value("HKCU", THEME_KEY, THEME_VALUE, 1, REG_DWORD)
    assert len(guard.data.entries) == 2
    assert reg.get_value("HKCU", THEME_KEY, THEME_VALUE) == (1, REG_DWORD)

    assert guard.restore_all() == []
    assert reg.get_value("HKCU", THEME_KEY, THEME_VALUE) is None
    assert not reg.key_exists("HKCU", THEME_KEY)
    assert guard.data.restored is True


def test_set_value_existing_key_preserves_original_across_calls(tmp_path: Path) -> None:
    reg = FakeRegistry({("HKCU", THEME_KEY, THEME_VALUE): (1, REG_DWORD)})
    guard = WindowsRegistryGuard(tmp_path / "guard.json", backend=reg)

    guard.set_value("HKCU", THEME_KEY, THEME_VALUE, 0, REG_DWORD)
    assert len(guard.data.entries) == 1
    assert guard.data.entries[0].kind == "reg_value"
    assert guard.data.entries[0].original_value == 1
    assert guard.data.entries[0].existed is True

    guard.set_value("HKCU", THEME_KEY, THEME_VALUE, 1, REG_DWORD)
    guard.set_value("HKCU", THEME_KEY, THEME_VALUE, 0, REG_DWORD)
    assert len(guard.data.entries) == 1
    assert reg.get_value("HKCU", THEME_KEY, THEME_VALUE) == (0, REG_DWORD)

    assert guard.restore_all() == []
    assert reg.get_value("HKCU", THEME_KEY, THEME_VALUE) == (1, REG_DWORD)
    assert reg.key_exists("HKCU", THEME_KEY)


def test_guard_theme_setter_defaults_to_one_and_restores(tmp_path: Path) -> None:
    reg = FakeRegistry()
    guard = WindowsRegistryGuard(tmp_path / "guard.json", backend=reg)
    setter = GuardThemeSetter(guard, reg)

    assert setter.get() == 1
    setter.set(0)
    assert setter.get() == 0
    assert len(guard.data.entries) == 2

    setter.set(1)
    assert setter.get() == 1
    assert len(guard.data.entries) == 2

    assert guard.restore_all() == []
    assert not reg.key_exists("HKCU", THEME_KEY)

    reg_bad = FakeRegistry({("HKCU", THEME_KEY, THEME_VALUE): ("bad", REG_SZ)})
    assert GuardThemeSetter(WindowsRegistryGuard(tmp_path / "g2.json", backend=reg_bad)).get() is None
