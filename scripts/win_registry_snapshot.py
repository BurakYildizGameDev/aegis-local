"""Windows kayıt defteri kabul anlık görüntüsü ve karşılaştırma aracı (W8, ADR 0046).

Kullanım:
    python scripts/win_registry_snapshot.py save <dosya.json>
    python scripts/win_registry_snapshot.py compare <önce.json> <sonra.json> \
        [--ignore KEY]... [--added-under KEY]...

`--added-under` verilirse eklemeler yalnız bu öneklerin altında sayılır; silinen ve değişen girdiler her
yerde sayılır. Koşu sırasında Windows kendi paketlerini (Store güncellemeleri) `Classes` altına kaydeder:
bunlar aracın bıraktığı iz değildir, ama aracın bir girdiyi silmesi ya da değiştirmesi her yerde hatadır.

Tek istisna: `HKLM\\Software\\Classes\\CLSID` altında varsayılan değeri ve alt anahtarı
olmayan bir anahtarın silinmesi yazılır ama hata sayılmaz.
Her GitHub makinesinde rastgele adlı iki boş anahtar var; Windows onları bazen koşu sırasında temizliyor
(51839962854, 51842716581).
"""

from __future__ import annotations

import argparse
import importlib
import json
import re
import sys
from collections.abc import Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass
from itertools import count
from pathlib import Path
from typing import Any

IS_WINDOWS: bool = sys.platform == "win32"

# (kök, yol, en_fazla_derinlik, yalnızca_varsayılan_değer)
SNAPSHOT_TARGETS: tuple[tuple[str, str, int | None, bool], ...] = (
    ("HKCU", r"Software\Classes", None, False),
    ("HKLM", r"Software\Classes", 3, True),
    ("HKCU", r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize", None, False),
    ("HKCU", r"Control Panel\Desktop", None, False),
    ("HKCU", r"Software\Microsoft\Windows\Windows Error Reporting", None, False),
)


_CLSID_KEY = re.compile(r"(hklm\\software\\classes\\clsid\\\{[0-9a-f-]{36}\}\\)\(key\)")


@dataclass(frozen=True)
class DiffResult:
    """İki kayıt defteri anlık görüntüsü arasındaki farklar."""

    added: dict[str, list[Any]]
    removed: dict[str, list[Any]]
    changed: dict[str, tuple[list[Any], list[Any]]]

    @property
    def has_diff(self) -> bool:
        return bool(self.added or self.removed or self.changed)


def serialize_value(value: Any, reg_type: int) -> Any:
    """Kayıt defteri değerini JSON'a uygun duruma getirir."""
    del reg_type
    if isinstance(value, bytes | bytearray | memoryview):
        return bytes(value).hex()
    if isinstance(value, list | tuple):
        return [str(item) for item in value]
    return value if value is None or isinstance(value, int | str) else str(value)


def flatten_tree(
    root_path: str,
    tree: Mapping[str, Any] | None,
    *,
    max_depth: int | None = None,
    defaults_only: bool = False,
) -> dict[str, list[Any]]:
    """İç içe kayıt defteri ağacını `yol\\ad -> [tip, değer]` düz sözlüğüne çevirir."""
    if tree is None:
        return {}
    out: dict[str, list[Any]] = {}

    def _walk(path: str, node: Mapping[str, Any], depth: int) -> None:
        out[f"{path}\\(Key)"] = ["KEY", None]
        raw_values = node.get("values")
        if isinstance(raw_values, Mapping):
            for name, pair in sorted(raw_values.items(), key=lambda kv: str(kv[0]).casefold()):
                val_name = str(name)
                if defaults_only and val_name != "":
                    continue
                if not isinstance(pair, list | tuple) or len(pair) < 2:
                    continue
                reg_type = int(pair[0])
                label = "(Default)" if val_name == "" else val_name
                out[f"{path}\\{label}"] = [reg_type, serialize_value(pair[1], reg_type)]
        if max_depth is not None and depth >= max_depth:
            return
        raw_keys = node.get("keys")
        if isinstance(raw_keys, Mapping):
            for sub, child in sorted(raw_keys.items(), key=lambda kv: str(kv[0]).casefold()):
                if str(sub) and isinstance(child, Mapping):
                    _walk(f"{path}\\{sub}", child, depth + 1)

    _walk(root_path.replace("/", "\\").rstrip("\\"), tree, 0)
    return out


def is_ignored(key: str, ignore_prefixes: Sequence[str]) -> bool:
    """Anahtar yolu verilen öneklerden biriyle (büyük/küçük harf duyarsız) eşleşiyor mu?"""
    key_norm = key.replace("/", "\\").casefold()
    for raw in ignore_prefixes:
        pref = raw.strip().replace("/", "\\").rstrip("\\").casefold()
        if pref and (key_norm == pref or key_norm.startswith(pref + "\\")):
            return True
    return False


def compare_snapshots(
    before: Mapping[str, Any],
    after: Mapping[str, Any],
    *,
    ignore: Sequence[str] = (),
    added_under: Sequence[str] = (),
) -> DiffResult:
    """İki düzleştirilmiş anlık görüntüyü karşılaştırır; `--ignore` öneklerini hariç tutar.

    `added_under` boş değilse eklemeler yalnız bu öneklerin altında sayılır.
    """

    def _index(snap: Mapping[str, Any]) -> dict[str, tuple[str, list[Any]]]:
        return {
            k.casefold(): (k, list(v) if isinstance(v, list | tuple) else [v])
            for k, v in snap.items()
            if not is_ignored(k, ignore)
        }

    b_map, a_map = _index(before), _index(after)
    added = {
        a_map[k][0]: a_map[k][1]
        for k in sorted(a_map.keys() - b_map.keys())
        if not added_under or is_ignored(a_map[k][0], added_under)
    }
    removed = {b_map[k][0]: b_map[k][1] for k in sorted(b_map.keys() - a_map.keys())}
    changed = {
        a_map[k][0]: (b_map[k][1], a_map[k][1])
        for k in sorted(b_map.keys() & a_map.keys())
        if b_map[k][1] != a_map[k][1]
    }
    return DiffResult(added=added, removed=removed, changed=changed)


def split_empty_clsid(diff: DiffResult, before: Mapping[str, Any]) -> tuple[DiffResult, list[str]]:
    """Silinenlerden, varsayılan değeri ve alt anahtarı olmayan `HKLM` CLSID anahtarlarını ayırır."""
    keys = [k.casefold() for k in before]
    empty = [
        key
        for key in diff.removed
        if (match := _CLSID_KEY.fullmatch(key.casefold()))
        and sum(other.startswith(match.group(1)) for other in keys) == 1
    ]
    removed = {key: value for key, value in diff.removed.items() if key not in empty}
    return DiffResult(added=diff.added, removed=removed, changed=diff.changed), empty


def format_diff(diff: DiffResult) -> str:
    """Karşılaştırma sonucunu okunur metne biçimlendirir."""
    if not diff.has_diff:
        return "Fark yok."
    lines = [
        *(f"+ eklendi: {k} = {v!r}" for k, v in diff.added.items()),
        *(f"- silindi: {k} = {v!r}" for k, v in diff.removed.items()),
        *(f"~ değişti: {k}: {old!r} -> {new!r}" for k, (old, new) in diff.changed.items()),
        f"Özet: {len(diff.added)} eklendi, {len(diff.removed)} silindi, {len(diff.changed)} değişti.",
    ]
    return "\n".join(lines)


def read_key_tree(
    hive: str,
    path: str,
    *,
    max_depth: int | None = None,
    defaults_only: bool = False,
) -> dict[str, Any] | None:
    """Windows kayıt defterinden bir anahtarın ağacını salt okunur okur."""
    winreg = importlib.import_module("winreg")
    root = winreg.HKEY_CURRENT_USER if hive == "HKCU" else winreg.HKEY_LOCAL_MACHINE
    flags = winreg.KEY_READ | winreg.KEY_WOW64_64KEY

    def _read(sub_path: str, depth: int) -> dict[str, Any] | None:
        values: dict[str, list[Any]] = {}
        sub_names: list[str] = []
        try:
            with winreg.OpenKey(root, sub_path, 0, flags) as key:
                if defaults_only:
                    with suppress(OSError):
                        raw_val, reg_type = winreg.QueryValueEx(key, "")
                        rt = int(reg_type)
                        values[""] = [rt, serialize_value(raw_val, rt)]
                else:
                    for idx in count():
                        try:
                            name, raw_val, reg_type = winreg.EnumValue(key, idx)
                        except OSError:
                            break
                        rt = int(reg_type)
                        values[str(name)] = [rt, serialize_value(raw_val, rt)]
                if max_depth is None or depth < max_depth:
                    for idx in count():
                        try:
                            sub_names.append(str(winreg.EnumKey(key, idx)))
                        except OSError:
                            break
        except OSError:
            return None
        keys: dict[str, dict[str, Any]] = {}
        for sub in sorted(sub_names):
            child = _read(f"{sub_path}\\{sub}", depth + 1)
            if child is not None:
                keys[sub] = child
        return {"values": values, "keys": keys}

    return _read(path, 0)


def collect_snapshot() -> dict[str, list[Any]]:
    """Kabul kapsamındaki tüm kayıt defteri anahtarlarını okuyup düzleştirir."""
    flat: dict[str, list[Any]] = {}
    for hive, path, depth, def_only in SNAPSHOT_TARGETS:
        tree = read_key_tree(hive, path, max_depth=depth, defaults_only=def_only)
        flat.update(flatten_tree(f"{hive}\\{path}", tree, max_depth=depth, defaults_only=def_only))
    return flat


def _load_json_snapshot(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Anlık görüntü JSON nesnesi olmalı")
    return data


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Windows kayıt defteri kabul anlık görüntüsü alır ve karşılaştırır."
    )
    sub = parser.add_subparsers(dest="command", required=True)
    save_p = sub.add_parser("save", help="Kayıt defteri anlık görüntüsünü JSON dosyasına yazar.")
    save_p.add_argument("output", type=Path, help="Çıktı JSON dosya yolu.")
    cmp_p = sub.add_parser("compare", help="İki kayıt defteri anlık görüntüsünü karşılaştırır.")
    cmp_p.add_argument("before", type=Path, help="Önceki anlık görüntü dosyası.")
    cmp_p.add_argument("after", type=Path, help="Sonraki anlık görüntü dosyası.")
    cmp_p.add_argument("--ignore", action="append", default=[], metavar="KEY", help="Yoksayılan önek.")
    cmp_p.add_argument(
        "--added-under",
        action="append",
        default=[],
        metavar="KEY",
        help="Eklemeler yalnız bu öneklerin altında sayılır (silinen/değişen her yerde sayılır).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """Komut satırı giriş noktası."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")  # GitHub Windows koşucusunda varsayılan cp1252
    args = _build_parser().parse_args(argv)
    if args.command == "save":
        if not IS_WINDOWS:
            print("Hata: anlık görüntü yalnızca Windows'ta alınabilir.", file=sys.stderr)
            return 2
        snapshot = collect_snapshot()
        args.output.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(snapshot, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
        args.output.write_text(payload, encoding="utf-8")
        print(f"Anlık görüntü kaydedildi: {args.output} ({len(snapshot)} girdi)")
        return 0

    try:
        before = _load_json_snapshot(args.before)
        after = _load_json_snapshot(args.after)
    except (OSError, ValueError) as exc:
        print(f"Hata: anlık görüntü okunamadı: {exc}", file=sys.stderr)
        return 2

    diff = compare_snapshots(before, after, ignore=args.ignore, added_under=args.added_under)
    diff, empty = split_empty_clsid(diff, before)
    for key in empty:
        print(f"  boş CLSID, Windows temizledi (sayılmadı): {key}")
    print(format_diff(diff))
    return 1 if diff.has_diff else 0


if __name__ == "__main__":
    sys.exit(main())
