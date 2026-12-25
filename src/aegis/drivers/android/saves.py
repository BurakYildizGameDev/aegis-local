"""Kayıt dosyası denetimi — Faz 22b, ADR 0060.

Sistem arka plandaki uygulamayı her an kapatabilir. Dosyasını önce boşaltıp sonra yazan uygulama o sırada
kapatılırsa kayıt kaybolur. `process_death` senaryosunda dosyalara üç kez bakılır: uygulama açıkken, süreç
öldürülünce (artık kimse yazmıyor) ve yeniden açılınca (uygulama yedekten onarmış olabilir).

Dosyalar debuggable uygulamada `run-as`, root'lu emülatörde `su 0` ile okunur. İçerik yalnız burada, sağlam mı
diye bakmak için kullanılır; motora dosya adı ve boyut gider.
"""

from __future__ import annotations

import io
import json
import re
import tarfile
import zipfile
import zlib
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any
from xml.etree import ElementTree

from aegis.core.errors import DriverError
from aegis.drivers.android.adb import AdbClient

SAVE_DIRS = ("files", "shared_prefs", "no_backup")  # veritabanlarını SQLite'ın kendi günlüğü korur
MAX_FILES = 200
MAX_FILE_BYTES = 1024 * 1024
MAX_TOTAL_BYTES = 8 * 1024 * 1024
MAX_UNPACKED = 32 * 1024 * 1024
MIN_BYTES = 8  # daha küçüğü kayıt değil işarettir
RESET_RATIO = 0.5  # yeniden açılınca bundan küçük kalan dosya onarılmamış, baştan yazılmıştır
REPAIR_S = 5.0  # hasar görülürse uygulamaya onarması için tanınan süre
# Kaybolması olağan dosyalar: geçici, yedek, kilit, günlük, önbellek
_BACKUPS = (".bak", ".backup", ".old", ".new", ".tmp")  # Android'in kendi yazıcıları da bunları bırakır
_TRANSIENT = re.compile(
    r"(^|[^a-z])(te?mp|temporary|bak|backup|lock|lck|logs?|cache|journal|wal|shm|crash\w*|session\w*)([^a-z]|$)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class SaveFile:
    size: int
    kind: str  # json | xml | gzip | zip | other


def _json(data: bytes) -> bool:
    try:
        json.loads(data)
    except (ValueError, RecursionError):
        return False
    return True


def _xml(data: bytes) -> bool:
    if b"<!DOCTYPE" in data or b"<!ENTITY" in data:
        return True  # varlık açılımı denenmez: karar verilmez
    try:
        ElementTree.fromstring(data)
    except (ElementTree.ParseError, ValueError, LookupError):
        return False
    return True


def _gzip(data: bytes) -> bool:
    unpacker = zlib.decompressobj(wbits=31)
    try:
        unpacker.decompress(data, MAX_UNPACKED)
    except zlib.error:
        return False
    return unpacker.eof or bool(unpacker.unconsumed_tail)


def _zip(data: bytes) -> bool:
    return zipfile.is_zipfile(io.BytesIO(data))


_CHECKS: dict[str, Callable[[bytes], bool]] = {"json": _json, "xml": _xml, "gzip": _gzip, "zip": _zip}


def kind_of(data: bytes) -> str:
    """Sağlam olduğu doğrulanabilen biçim; değilse `other` (yalnız boşalması ve kaybolması görülür)."""
    head = data.lstrip()[:1]
    for kind, looks in (
        ("gzip", data.startswith(b"\x1f\x8b")),
        ("zip", data.startswith(b"PK\x03\x04")),
        ("xml", head == b"<"),
        ("json", head in (b"{", b"[")),
    ):
        if looks and _CHECKS[kind](data):
            return kind
    return "other"


def problem_of(before: SaveFile, data: bytes | None) -> str | None:
    if data is None:
        return "missing"
    if not data.strip(b"\0"):
        return "empty"
    check = _CHECKS.get(before.kind)
    return "broken" if check is not None and not check(data) else None


def parse_listing(text: str) -> dict[str, tuple[int, int]]:
    """`stat -c '%s %Y %n'` → yol: (boyut, son değişiklik)."""
    out: dict[str, tuple[int, int]] = {}
    for line in text.splitlines():
        size, _, rest = line.strip().partition(" ")
        changed, _, path = rest.partition(" ")
        if size.isdigit() and changed.isdigit() and path:
            out[path] = (int(size), int(changed))
    return out


def _has_backup(path: str, listing: dict[str, tuple[int, int]]) -> bool:
    folder, _, name = path.rpartition("/")
    stem = f"{folder}/{name.rsplit('.', 1)[0]}"
    names = [base + suffix for base in (path, stem) for suffix in _BACKUPS]
    return any(listing.get(name, (0, 0))[0] for name in names if name != path)


class SaveWatch:
    def __init__(
        self, adb: AdbClient, package: str, prefix: tuple[str, ...], sleep: Callable[[float], None]
    ) -> None:
        self.adb = adb
        self._prefix = prefix
        self._sleep = sleep
        self.package = package
        self._before: dict[str, SaveFile] = {}
        self._hurt: dict[str, str] = {}
        self.checked = 0  # son denemede izlenen dosya sayısı: sessizlik "bakılamadı" demek olabilir

    @classmethod
    def as_app(cls, adb: AdbClient, package: str, sleep: Callable[[float], None]) -> SaveWatch:
        return cls(adb, package, ("run-as", package), sleep)

    @classmethod
    def as_root(cls, adb: AdbClient, package: str, sleep: Callable[[float], None]) -> SaveWatch:
        inside = ("su", "0", "sh", "-c", 'cd "$0" && exec "$@"', f"/data/user/0/{package}")
        return cls(adb, package, inside, sleep)

    # ------------------------------------------------------------ üç bakış
    def app_running(self) -> None:
        """Süreç öldürülmeden önce, uygulama açıkken: sağlam dosyalar."""
        self._before, self._hurt, self.checked = {}, {}, 0
        listing = self._list()
        if listing is None:
            return
        wanted: list[str] = []
        total = 0
        for path, (size, _) in sorted(listing.items(), key=lambda item: (-item[1][1], item[0])):
            if not MIN_BYTES <= size <= MAX_FILE_BYTES or _TRANSIENT.search(path):
                continue
            if len(wanted) >= MAX_FILES or total + size > MAX_TOTAL_BYTES:
                break
            wanted.append(path)
            total += size
        contents = self._read(wanted) or {}
        self._before = {
            path: SaveFile(len(data), kind_of(data)) for path, data in contents.items() if data.strip(b"\0")
        }
        self.checked = len(self._before)

    def app_killed(self) -> None:
        """Süreç öldü: dosyalar artık değişmez."""
        self._hurt = {path: problem for path, (problem, _) in self._damage(self._before).items()}

    def app_restored(self) -> list[dict[str, Any]]:
        """Uygulama yeniden açıldı: hasarlı kalan ya da baştan yazılan dosyalar."""
        before, hurt = self._before, self._hurt
        self._before, self._hurt = {}, {}
        if not hurt:
            return []
        self._sleep(REPAIR_S)
        suspects = {path: before[path] for path in hurt}
        listing = self._list()
        if listing is None:
            return []
        still = self._damage(suspects)
        out: list[dict[str, Any]] = []
        for path in sorted(suspects):
            size = listing.get(path, (0, 0))[0]
            if path not in still and size >= suspects[path].size * RESET_RATIO:
                continue  # uygulama yedekten onardı
            if path in still and _has_backup(path, listing):
                continue  # uygulama dosyayı henüz okumadı; okuyunca yedekten onarabilir
            out.append(
                {
                    "path": path,
                    "problem": hurt[path],
                    "format": suspects[path].kind,
                    "bytes_before": suspects[path].size,
                    "bytes_after": size,
                    "after_restart": "rewritten" if path not in still else still[path][0],
                }
            )
        return out

    def _damage(self, files: dict[str, SaveFile]) -> dict[str, tuple[str, int]]:
        if not files:
            return {}
        listing = self._list()
        if not listing:
            return {}  # okunamadı: "hepsi kayboldu" denmez
        present = [p for p in files if p in listing and listing[p][0] <= MAX_FILE_BYTES]
        contents = self._read([p for p in present if listing[p][0]])
        if contents is None:
            return {}
        out: dict[str, tuple[str, int]] = {}
        for path, before in files.items():
            if path in listing and path not in present:
                continue  # büyüdü: okunmaz
            size = listing.get(path, (0, 0))[0]
            if path in listing and size and path not in contents:
                continue  # listede var ama okunamadı
            data = None if path not in listing else contents.get(path, b"")
            problem = problem_of(before, data)
            if problem is not None:
                out[path] = (problem, size)
        return out

    # ------------------------------------------------------------ cihaz
    def _list(self) -> dict[str, tuple[int, int]] | None:
        # Olmayan dizin için find hata verir ama diğerlerini listeler: dönüş koduna bakılmaz.
        find = ("find", *SAVE_DIRS, "-type", "f", "-exec", "stat", "-c", "%s %Y %n", "{}", "+")
        try:
            result = self.adb.shell(*self._prefix, *find, check=False, timeout_s=20)
        except DriverError:
            return None
        return parse_listing(result.stdout) or None

    def _read(self, paths: Iterable[str]) -> dict[str, bytes] | None:
        """Tek aktarımda (`tar`); dosyalar bu bilgisayarın diskine yazılmaz."""
        names = list(paths)
        if not names:
            return {}
        try:
            raw = self.adb.exec_out(*self._prefix, "tar", "-cf", "-", *names, timeout_s=30)
            with tarfile.open(fileobj=io.BytesIO(raw), mode="r:") as archive:
                out: dict[str, bytes] = {}
                for member in archive:
                    source = archive.extractfile(member) if member.isfile() else None
                    if source is not None:
                        out[member.name.removeprefix("./")] = source.read()
                return out
        except (DriverError, tarfile.TarError, EOFError):
            return None
