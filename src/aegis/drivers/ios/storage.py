"""Uygulamanın veri klasöründe değer arama — ADR 0052 §7. Yalnızca okur.

Simülatörde veri klasörü Mac'in diskindedir. `UserDefaults` dosyaları (ikili plist) anahtarıyla, SQLite
veritabanları tablo ve sütunuyla, kalan dosyalar ham metin olarak aranır."""

from __future__ import annotations

import os
import plistlib
import shutil
import tempfile
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any

from aegis.core.canary import StorageHit, StorageScan, StoreKind
from aegis.core.textsearch import AhoCorasick
from aegis.drivers.android.storage import StoredFile, excerpt, sqlite_hits

MAX_FILES = 5000
MAX_DEPTH = 40
_SQLITE_MAGIC = b"SQLite format 3\x00"
_SIDES = ("-wal", "-journal")
_SKIP_SUFFIXES = (".png", ".jpg", ".jpeg", ".ktx", ".heic", ".mp4", "-shm")
_SYSTEM_DIRS = frozenset({"SplashBoard", "SystemData"})  # iOS'un kendi dosyaları


def scan(root: Path, values: Iterable[str], max_file_kb: int, max_db_kb: int) -> StorageScan:
    automaton = AhoCorasick(values)
    hits: list[StorageHit] = []
    skipped: list[str] = []
    files = total = 0
    for path in _walk(root):
        rel = path.relative_to(root).as_posix()
        if files >= MAX_FILES:
            skipped.append(f"dosya sınırı: {MAX_FILES}")
            break
        try:
            size = path.stat().st_size
            with path.open("rb") as handle:
                is_db = handle.read(len(_SQLITE_MAGIC)) == _SQLITE_MAGIC
            limit = max_db_kb if is_db or rel.endswith(_SIDES) else max_file_kb
            if size > limit * 1024:
                skipped.append(f"{rel}: {size // 1024} KB > {limit} KB")
                continue
            data = path.read_bytes()
        except OSError as exc:
            skipped.append(f"{rel}: okunamadı ({type(exc).__name__})")
            continue
        files += 1
        total += len(data)
        found = _database(path, rel, size, automaton) if is_db else None
        if found is None and rel.endswith(".plist"):
            found = _plist(data, rel, automaton)
        hits += _raw(data, rel, automaton) if found is None else found
    return StorageScan(
        supported=True, files_scanned=files, bytes_scanned=total, skipped=tuple(skipped), hits=tuple(hits)
    )


def _walk(root: Path) -> Iterator[Path]:
    for folder, folders, names in os.walk(root):  # bağlantılar izlenmez
        folders[:] = sorted(d for d in folders if d not in _SYSTEM_DIRS)
        for name in sorted(names):
            path = Path(folder, name)
            if not name.endswith(_SKIP_SUFFIXES) and path.is_file() and not path.is_symlink():
                yield path


def _store(rel: str) -> StoreKind:
    if rel.startswith("Library/Preferences/"):
        return "prefs"
    return "db" if rel.endswith(_SIDES) else "files"


def _database(path: Path, rel: str, size: int, automaton: AhoCorasick) -> list[StorageHit] | None:
    """Kopyası açılır: özgün dosyanın WAL'ı değişmesin."""
    with tempfile.TemporaryDirectory(prefix="aegis_store_") as tmp:
        copy = Path(tmp, "kopya.db")
        shutil.copyfile(path, copy)
        for side in _SIDES:
            source = path.with_name(path.name + side)
            if source.is_file():
                shutil.copyfile(source, copy.with_name(copy.name + side))
        return sqlite_hits(copy, automaton, StoredFile(rel, size))


def _plist(data: bytes, rel: str, automaton: AhoCorasick) -> list[StorageHit] | None:
    try:
        root = plistlib.loads(data)
    except Exception:  # bozuk plist: ham arama
        return None
    hits: dict[tuple[str, str], StorageHit] = {}

    def walk(value: Any, key: str, depth: int) -> None:
        if depth > MAX_DEPTH:
            return
        if isinstance(value, dict):
            for name, item in value.items():
                walk(str(name), key, depth + 1)
                walk(item, f"{key}.{name}" if key else str(name), depth + 1)
        elif isinstance(value, list):
            for item in value:
                walk(item, key, depth + 1)
        else:
            text = value.decode("utf-8", errors="ignore") if isinstance(value, bytes) else value
            if not isinstance(text, str):
                return
            for match in automaton.find_all(text):
                hits.setdefault(
                    (match.value, key),
                    StorageHit(
                        value=match.value,
                        path=rel,
                        store=_store(rel),
                        location=_safe_key(key, automaton),
                        excerpt=excerpt(text, match.start, match.end),
                    ),
                )

    walk(root, "", 0)
    return list(hits.values())


def _safe_key(key: str, automaton: AhoCorasick) -> str:
    """Anahtar adının kendisi aranan değerse konuma yazılmaz."""
    return "" if automaton.contains_any(key) else key[:200]


def _raw(data: bytes, rel: str, automaton: AhoCorasick) -> list[StorageHit]:
    text = data.decode("utf-8", errors="ignore")
    first = {match.value: match for match in reversed(automaton.find_all(text))}
    return [
        StorageHit(value=value, path=rel, store=_store(rel), excerpt=excerpt(text, match.start, match.end))
        for value, match in first.items()
    ]
