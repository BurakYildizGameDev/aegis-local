"""scripts/win_registry_snapshot.py düzleştirme ve karşılaştırma birim testleri."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

import pytest

_SCRIPT_PATH = Path(__file__).resolve().parents[3] / "scripts" / "win_registry_snapshot.py"


def _load_script() -> Any:
    spec = importlib.util.spec_from_file_location("win_registry_snapshot", _SCRIPT_PATH)
    assert spec is not None
    assert spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


snap_mod = _load_script()


def _node(values: dict[str, list[Any]] | None = None, **keys: Any) -> dict[str, Any]:
    return {"values": values or {}, "keys": keys}


def test_flatten_tree_full_binary_and_none() -> None:
    assert snap_mod.flatten_tree(r"HKCU\Software\Classes", None) == {}

    cmd_node = _node({"": [1, r'"C:\app.exe" "%1"']})
    tree = _node(
        {"": [1, "URL:Demo"], "URL Protocol": [1, ""], "Blob": [3, b"\x01\x02\xab"]},
        shell=_node(open=_node(command=cmd_node)),
    )
    flat = snap_mod.flatten_tree(r"HKCU\Software\Classes\demo", tree)
    assert flat[r"HKCU\Software\Classes\demo\(Key)"] == ["KEY", None]
    assert flat[r"HKCU\Software\Classes\demo\(Default)"] == [1, "URL:Demo"]
    assert flat[r"HKCU\Software\Classes\demo\URL Protocol"] == [1, ""]
    assert flat[r"HKCU\Software\Classes\demo\Blob"] == [3, "0102ab"]
    assert flat[r"HKCU\Software\Classes\demo\shell\open\command\(Default)"] == [1, r'"C:\app.exe" "%1"']


def test_flatten_tree_defaults_only_and_max_depth() -> None:
    lvl3 = _node({"": [1, "l3"]}, lvl4=_node({"": [1, "too-deep"]}))
    lvl1 = _node({"": [1, "l1"], "Hidden": [1, "skip"]}, lvl2=_node({"": [1, "l2"]}, lvl3=lvl3))
    tree = _node({"": [1, "root-def"], "Extra": [4, 99]}, lvl1=lvl1)

    flat = snap_mod.flatten_tree(r"HKLM\Software\Classes", tree, max_depth=3, defaults_only=True)
    assert r"HKLM\Software\Classes\(Default)" in flat
    assert r"HKLM\Software\Classes\Extra" not in flat
    assert r"HKLM\Software\Classes\lvl1\Hidden" not in flat
    assert flat[r"HKLM\Software\Classes\lvl1\lvl2\lvl3\(Default)"] == [1, "l3"]
    assert r"HKLM\Software\Classes\lvl1\lvl2\lvl3\lvl4\(Key)" not in flat
    assert r"HKLM\Software\Classes\lvl1\lvl2\lvl3\lvl4\(Default)" not in flat


def test_compare_snapshots_diff_and_ignore_prefix() -> None:
    before = {
        r"HKCU\Software\Classes\a\(Default)": [1, "eski"],
        r"HKCU\Software\Classes\silinen\(Key)": ["KEY", None],
        r"HKCU\Software\MyApp\token": [1, "1"],
        r"HKCU\Software\MyApp2\keep": [1, "1"],
    }
    after = {
        r"HKCU\Software\Classes\a\(Default)": [1, "yeni"],
        r"HKCU\Software\Classes\eklenen\(Key)": ["KEY", None],
        r"HKCU\Software\MyApp\token": [1, "2"],
        r"HKCU\Software\MyApp2\keep": [1, "2"],
    }

    diff_all = snap_mod.compare_snapshots(before, after)
    assert diff_all.has_diff
    assert list(diff_all.added) == [r"HKCU\Software\Classes\eklenen\(Key)"]
    assert list(diff_all.removed) == [r"HKCU\Software\Classes\silinen\(Key)"]
    assert set(diff_all.changed) == {
        r"HKCU\Software\Classes\a\(Default)",
        r"HKCU\Software\MyApp\token",
        r"HKCU\Software\MyApp2\keep",
    }

    diff_ignored = snap_mod.compare_snapshots(before, after, ignore=[r"hkcu\software\myapp"])
    assert r"HKCU\Software\MyApp\token" not in diff_ignored.changed
    assert r"HKCU\Software\MyApp2\keep" in diff_ignored.changed


def test_cli_compare_exit_codes_and_non_windows_save(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    before_path = tmp_path / "before.json"
    after_path = tmp_path / "after.json"
    before_path.write_text(json.dumps({r"HKCU\Software\Classes\a": [1, "1"]}), encoding="utf-8")
    after_path.write_text(json.dumps({r"HKCU\Software\Classes\a": [1, "1"]}), encoding="utf-8")

    assert snap_mod.main(["compare", str(before_path), str(after_path)]) == 0
    assert "Fark yok" in capsys.readouterr().out

    changed = {r"HKCU\Software\Classes\a": [1, "2"], r"HKCU\Software\Classes\b": [1, "x"]}
    after_path.write_text(json.dumps(changed), encoding="utf-8")
    assert snap_mod.main(["compare", str(before_path), str(after_path)]) == 1
    out = capsys.readouterr().out
    assert "değişti" in out
    assert "eklendi" in out

    argv_ign = ["compare", str(before_path), str(after_path), "--ignore", r"HKCU\Software\Classes"]
    assert snap_mod.main(argv_ign) == 0

    monkeypatch.setattr(snap_mod, "IS_WINDOWS", False)
    assert snap_mod.main(["save", str(tmp_path / "out.json")]) == 2
    assert "Windows" in capsys.readouterr().err


def test_added_under_limits_only_additions() -> None:
    """Windows'un koşu sırasında kaydettiği paketler sayılmaz; silme ve değişiklik her yerde sayılır."""
    before = {"HKCU\\Software\\Classes\\txtfile\\(Default)": [1, "Metin"], "HKCU\\Other\\v": [1, "a"]}
    after = {
        "HKCU\\Software\\Classes\\AppXabc\\(Default)": [1, "Feedback Hub"],
        "HKCU\\Software\\Classes\\.aegisnote\\(Default)": [1, "AegisTargetWin.Note"],
        "HKCU\\Other\\v": [1, "b"],
    }
    diff = snap_mod.compare_snapshots(before, after, added_under=["HKCU\\Software\\Classes\\.aegisnote"])
    assert list(diff.added) == ["HKCU\\Software\\Classes\\.aegisnote\\(Default)"]
    assert list(diff.removed) == ["HKCU\\Software\\Classes\\txtfile\\(Default)"]
    assert list(diff.changed) == ["HKCU\\Other\\v"]


def test_removed_empty_clsid_is_reported_but_not_counted(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """GitHub makinelerindeki rastgele adlı boş anahtarlar; dolu anahtarın silinmesi yine hatadır."""
    guid = "{25268BE1-FEE0-4CF2-BBE6-DC00C870768B}"
    machine = rf"HKLM\Software\Classes\CLSID\{guid}"
    user = rf"HKCU\Software\Classes\CLSID\{guid}"
    key: list[Any] = ["KEY", None]

    def compare(before: dict[str, Any]) -> int:
        old, new = tmp_path / "once.json", tmp_path / "sonra.json"
        old.write_text(json.dumps(before), encoding="utf-8")
        new.write_text("{}", encoding="utf-8")
        return int(snap_mod.main(["compare", str(old), str(new)]))

    assert compare({rf"{machine}\(Key)": key}) == 0
    assert guid in capsys.readouterr().out
    assert compare({rf"{machine}\(Key)": key, rf"{machine}\(Default)": [1, "Uygulama"]}) == 1
    assert compare({rf"{machine}\(Key)": key, rf"{machine}\InprocServer32\(Key)": key}) == 1
    assert compare({rf"{user}\(Key)": key}) == 1
    assert compare({r"HKLM\Software\Classes\aegisnotes\(Key)": key}) == 1
