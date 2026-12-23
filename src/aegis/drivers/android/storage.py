"""Uygulama depolaması incelemesi — TDD-2 §6.11, ADR 0010.

Yalnızca `debuggable=true` APK'larda `run-as` çalışır (root yok). Akış:

    run-as <pkg> find <dizinler> -type f -exec stat -c '%s %n' {} +   → dosya listesi + boyut
    exec-out run-as <pkg> cat <dosya>                                → içerik host'a (bayt)

- `shared_prefs/*.xml`, `files/`, `no_backup/`, `cache/`: en fazla `max_file_kb`; metin olarak aranır,
  prefs'te konum anahtar adıdır (`<string name="pwd">`).
- `databases/*.db`: en fazla `max_db_kb`; `-wal`/`-journal` eşleriyle birlikte host'ta geçici dizine
  kopyalanır ve `sqlite3` ile tüm TEXT/BLOB sütunları taranır (konum `tablo.sütun`). Açılamazsa
  (SQLCipher, bozuk) ham bayt araması yapılır. WAL'daki henüz birleştirilmemiş yazımlar da bulunur.

Dosya içeriği motora taşınmaz; yalnızca eşleşmeler döner ve alıntıda değer `«…»` ile maskelenir.
"""

from __future__ import annotations

import re
import sqlite3
import tempfile
from collections.abc import Iterable
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from aegis.core.canary import StorageHit, StorageScan, StoreKind
from aegis.core.errors import DriverError
from aegis.core.textsearch import AhoCorasick
from aegis.drivers.android.adb import AdbClient

SCAN_DIRS: tuple[str, ...] = ("shared_prefs", "databases", "files", "no_backup", "cache")
_SKIP_SUFFIX = (".so", ".odex", ".vdex", ".oat", ".dex", ".apk", ".png", ".jpg", ".webp")
_DB_SIDE = ("-wal", "-journal", "-shm")
_PREF_KEY = re.compile(r'name="([^"]{1,200})"')
EXCERPT = 160
MASK = "«…»"


@dataclass(frozen=True)
class StoredFile:
    path: str  # veri dizinine göre (shared_prefs/login.xml)
    size: int

    @property
    def store(self) -> StoreKind:
        head = self.path.split("/", 1)[0]
        return {"shared_prefs": "prefs", "databases": "db", "files": "files"}.get(head, "other")  # type: ignore[return-value]

    @property
    def is_db(self) -> bool:
        return self.path.startswith("databases/") and not self.path.endswith(_DB_SIDE)


def parse_stat_listing(text: str) -> list[StoredFile]:
    """`stat -c '%s %n'` çıktısı → dosyalar (`./` öneki atılır, boşluklu adlar korunur)."""
    out: list[StoredFile] = []
    for line in text.splitlines():
        size, _, name = line.strip().partition(" ")
        if not size.isdigit() or not name:
            continue
        rel = name[2:] if name.startswith("./") else name
        if rel.endswith(_SKIP_SUFFIX):
            continue
        out.append(StoredFile(rel, int(size)))
    return sorted(out, key=lambda f: f.path)


def excerpt(text: str, start: int, end: int) -> str:
    """Eşleşmenin bulunduğu satırdan kısa alıntı; değer maskeli."""
    line_start = text.rfind("\n", 0, start) + 1
    line_end = text.find("\n", end)
    line_end = len(text) if line_end == -1 else line_end
    left = max(line_start, start - EXCERPT // 2)
    right = min(line_end, end + EXCERPT // 2)
    shown = text[left:start] + MASK + text[end:right]
    return shown.replace(text[start:end], MASK).strip()  # değer aynı satırda yinelenebilir


def text_hits(text: str, automaton: AhoCorasick, file: StoredFile) -> list[StorageHit]:
    hits: list[StorageHit] = []
    seen: set[str] = set()
    for match in automaton.find_all(text):
        if match.value in seen:
            continue
        seen.add(match.value)
        location = ""
        if file.store == "prefs":
            line_start = text.rfind("\n", 0, match.start) + 1
            key = _PREF_KEY.search(text, line_start, match.start)
            location = key.group(1) if key else ""
        hits.append(
            StorageHit(
                value=match.value,
                path=file.path,
                store=file.store,
                location=location,
                excerpt=excerpt(text, match.start, match.end),
            )
        )
    return hits


def sqlite_hits(db_path: Path, automaton: AhoCorasick, file: StoredFile) -> list[StorageHit] | None:
    """Tüm tabloların TEXT/BLOB değerlerinde arar; veritabanı açılamazsa None (ham aramaya düşülür)."""
    hits: list[StorageHit] = []
    seen: set[tuple[str, str]] = set()
    try:
        # Geçici kopya: yazılabilir açılır ki WAL (-shm olmadan da) birleştirilebilsin.
        with closing(sqlite3.connect(str(db_path))) as conn:
            conn.text_factory = lambda b: b.decode("utf-8", errors="replace")
            tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")]
            for table in tables:
                quoted = '"' + table.replace('"', '""') + '"'
                cursor = conn.execute(f"SELECT * FROM {quoted}")
                columns = [d[0] for d in cursor.description or ()]
                for row in cursor:
                    for column, cell in zip(columns, row, strict=False):
                        if isinstance(cell, bytes):
                            cell = cell.decode("utf-8", errors="ignore")
                        if not isinstance(cell, str) or not cell:
                            continue
                        for match in automaton.find_all(cell):
                            key = (match.value, f"{table}.{column}")
                            if key in seen:
                                continue
                            seen.add(key)
                            hits.append(
                                StorageHit(
                                    value=match.value,
                                    path=file.path,
                                    store="db",
                                    location=f"{table}.{column}",
                                    excerpt=excerpt(cell, match.start, match.end),
                                )
                            )
    except sqlite3.DatabaseError:
        return None
    return hits


class AppStorage:
    def __init__(self, adb: AdbClient, package: str, max_file_kb: int = 1024, max_db_kb: int = 51200) -> None:
        self.adb = adb
        self.package = package
        self.max_file_bytes = max_file_kb * 1024
        self.max_db_bytes = max_db_kb * 1024

    def list_files(self) -> list[StoredFile]:
        # Var olmayan dizinler için find hata verir (rc ≠ 0) ama diğerlerini listeler: check=False.
        result = self.adb.shell(
            "run-as", self.package, "find", *SCAN_DIRS,
            "-type", "f", "-exec", "stat", "-c", "%s %n", "{}", "+",
            check=False,
            timeout_s=30,
        )  # fmt: skip
        if "run-as:" in result.output and "not debuggable" in result.output:
            raise DriverError(f"run-as kullanılamıyor: {result.output.strip()[:200]}")
        return parse_stat_listing(result.stdout)

    def read_file(self, path: str) -> bytes:
        return self.adb.exec_out("run-as", self.package, "cat", path, timeout_s=60)

    def scan(self, values: Iterable[str]) -> StorageScan:
        automaton = AhoCorasick(values)
        files = self.list_files()
        names = {f.path for f in files}
        hits: list[StorageHit] = []
        skipped: list[str] = []
        scanned = 0
        total = 0
        with tempfile.TemporaryDirectory(prefix="aegis_store_") as tmp:
            for file in files:
                limit = self.max_db_bytes if file.store == "db" else self.max_file_bytes
                if file.size > limit:
                    skipped.append(f"{file.path}: {file.size // 1024} KB > {limit // 1024} KB")
                    continue
                if file.path.endswith(_DB_SIDE) and file.path.rsplit("-", 1)[0] in names:
                    continue  # ana veritabanıyla birlikte okunur
                try:
                    data = self.read_file(file.path)
                except DriverError as exc:
                    skipped.append(f"{file.path}: okunamadı ({type(exc).__name__})")
                    continue
                scanned += 1
                total += len(data)
                if file.is_db:
                    hits.extend(self._scan_db(file, data, names, Path(tmp), automaton))
                else:
                    hits.extend(text_hits(data.decode("utf-8", errors="ignore"), automaton, file))
        return StorageScan(
            supported=True,
            files_scanned=scanned,
            bytes_scanned=total,
            skipped=tuple(skipped),
            hits=tuple(hits),
        )

    def _scan_db(
        self, file: StoredFile, data: bytes, names: set[str], tmp: Path, automaton: AhoCorasick
    ) -> list[StorageHit]:
        local = tmp / PurePosixPath(file.path).name
        local.write_bytes(data)
        side_data: list[tuple[str, bytes]] = []
        for suffix in ("-wal", "-journal"):
            side = file.path + suffix
            if side in names:
                try:
                    content = self.read_file(side)
                except DriverError:
                    continue
                (tmp / (local.name + suffix)).write_bytes(content)
                side_data.append((side, content))
        found = sqlite_hits(local, automaton, file)
        if found is None:  # şifreli/bozuk: ham bayt araması (konumsuz)
            found = text_hits(data.decode("utf-8", errors="ignore"), automaton, file)
        # WAL'ı sqlite birleştiremediyse (ör. -shm yok) ham arama yedek olsun.
        values = {h.value for h in found}
        for side, content in side_data:
            side_file = StoredFile(side, len(content))
            found += [
                h.model_copy(update={"store": "db"})
                for h in text_hits(content.decode("utf-8", errors="ignore"), automaton, side_file)
                if h.value not in values
            ]
        return found
