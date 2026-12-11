"""`drivers/android/storage.py`: run-as listesi, prefs/dosya/sqlite (+WAL) taraması, boyut sınırı."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

from aegis.core.textsearch import AhoCorasick
from aegis.drivers.android.adb import AdbClient, CompletedCommand
from aegis.drivers.android.storage import (
    AppStorage,
    StoredFile,
    excerpt,
    parse_stat_listing,
    sqlite_hits,
    text_hits,
)

PKG = "com.aegis.target"
PWD = "Agc!abcdef-0003-k2"
EMAIL = "aegis+AGC-abcdef-0004-q1@example.com"
PREFS = f"""<?xml version='1.0' encoding='utf-8' standalone='yes' ?>
<map>
    <string name="email">{EMAIL}</string>
    <string name="pwd">{PWD}</string>
</map>
"""


class StubAdb(AdbClient):
    def __init__(self, listing: str, files: dict[str, bytes]) -> None:
        super().__init__(Path("adb"), "emulator-5554")
        self.listing = listing
        self.files = files
        self.calls: list[tuple[str, ...]] = []

    def shell(self, *argv: str, timeout_s: float | None = None, check: bool = True) -> CompletedCommand:
        self.calls.append(argv)
        return CompletedCommand(("adb",), 1, self.listing, "find: no_backup: No such file or directory", 0.0)

    def exec_out(self, *argv: str, timeout_s: float | None = None) -> bytes:
        self.calls.append(argv)
        assert argv[:3] == ("run-as", PKG, "cat")
        return self.files[argv[3]]


def _db(path: Path, wal: bool = False) -> bytes:
    with closing(sqlite3.connect(path)) as conn:
        if wal:
            conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("CREATE TABLE notes (id INTEGER PRIMARY KEY, title TEXT, body BLOB)")
        conn.execute("INSERT INTO notes (title, body) VALUES (?, ?)", ("x", f"gizli {PWD}".encode()))
        conn.commit()
    return path.read_bytes()


def test_parse_stat_listing() -> None:
    files = parse_stat_listing(
        "120 ./shared_prefs/login.xml\n4096 ./databases/notes.db\n"
        "0 ./files/my draft.txt\nx bad\n9 ./files/lib.so\n"
    )
    assert [(f.path, f.size, f.store) for f in files] == [
        ("databases/notes.db", 4096, "db"),
        ("files/my draft.txt", 0, "files"),
        ("shared_prefs/login.xml", 120, "prefs"),
    ]
    assert files[0].is_db
    assert not StoredFile("databases/notes.db-wal", 1).is_db


def test_prefs_hits_have_key_location_and_masked_excerpt() -> None:
    hits = text_hits(PREFS, AhoCorasick([PWD, EMAIL, "absent"]), StoredFile("shared_prefs/login.xml", 1))
    assert [(h.value, h.location, h.store) for h in hits] == [
        (EMAIL, "email", "prefs"),
        (PWD, "pwd", "prefs"),
    ]
    assert PWD not in hits[1].excerpt
    assert hits[1].excerpt == '<string name="pwd">«…»</string>'
    assert excerpt("a\nbcXYZde\nf", 4, 7) == "bc«…»de"


def test_sqlite_hits_text_and_blob(tmp_path: Path) -> None:
    db = tmp_path / "notes.db"
    _db(db)
    hits = sqlite_hits(db, AhoCorasick([PWD]), StoredFile("databases/notes.db", 1))
    assert hits is not None
    assert [(h.location, h.store) for h in hits] == [("notes.body", "db")]
    junk = tmp_path / "enc.db"
    junk.write_bytes(b"not a database at all " * 100)
    assert sqlite_hits(junk, AhoCorasick([PWD]), StoredFile("databases/enc.db", 1)) is None


def test_scan_reads_prefs_db_with_wal_and_skips_big(tmp_path: Path) -> None:
    src = tmp_path / "src"
    src.mkdir()
    db_bytes = _db(src / "notes.db", wal=True)
    wal = src / "notes.db-wal"
    files = {
        "shared_prefs/login.xml": PREFS.encode(),
        "shared_prefs/secure_prefs.xml": b'<map><string name="AT">AQ8k2nvX+YbP</string></map>',
        "databases/notes.db": db_bytes,
        "databases/notes.db-wal": wal.read_bytes() if wal.exists() else b"",
        "files/big.bin": b"x",
    }
    listing = "\n".join(
        [
            f"{len(files['shared_prefs/login.xml'])} ./shared_prefs/login.xml",
            f"{len(files['shared_prefs/secure_prefs.xml'])} ./shared_prefs/secure_prefs.xml",
            f"{len(db_bytes)} ./databases/notes.db",
            f"{len(files['databases/notes.db-wal'])} ./databases/notes.db-wal",
            f"{5 * 1024 * 1024} ./files/big.bin",
        ]
    )
    adb = StubAdb(listing, files)
    scan = AppStorage(adb, PKG, max_file_kb=1024, max_db_kb=51200).scan((PWD, EMAIL))
    assert scan.supported
    assert scan.error is None
    found = sorted((h.path, h.location) for h in scan.hits)
    assert ("shared_prefs/login.xml", "pwd") in found
    assert ("shared_prefs/login.xml", "email") in found
    assert any(path.startswith("databases/notes.db") for path, _ in found)
    assert not any("secure_prefs" in path for path, _ in found)  # şifreli: düz değer yok
    assert scan.skipped == ("files/big.bin: 5120 KB > 1024 KB",)
    assert scan.files_scanned == 3  # wal ana veritabanıyla birlikte okunur, ayrı sayılmaz
    find = adb.calls[0]
    assert find[:3] == ("run-as", PKG, "find")
    assert "shared_prefs" in find
    assert "databases" in find
