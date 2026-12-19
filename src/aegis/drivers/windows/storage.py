"""Windows uygulama depolaması ve kayıt defteri gizlilik taraması — ADR 0044 §3.

Yalnızca okuma yapar; hiçbir dosya veya kayıt defteri değeri değiştirilmez.
- Dosyalar: UTF-8 ve UTF-16LE bayt araması; dosya <= 20 MB, tarama <= 200 MB, en çok 5000 dosya.
  Sembolik bağlantılar ve NTFS junction'lar izlenmez (W4 kopya kuralı); çökme dökümleri taranmaz.
- Kayıt defteri: HKCU altında alt anahtarlarıyla `KEY_READ`; `REG_SZ`, `REG_EXPAND_SZ`, `REG_MULTI_SZ`
  metin, `REG_BINARY` UTF-8/UTF-16LE bayt olarak aranır.
- Alıntılar Android depolama taramasıyla aynı biçimde maskelenir (değer `«…»` ile değiştirilir).
"""

from __future__ import annotations

import importlib
import os
import re
import stat
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from typing import Any, Protocol

from aegis.core.canary import StorageHit, StorageScan, StoreKind
from aegis.core.textsearch import AhoCorasick
from aegis.drivers.windows import process, win32

MAX_FILE_BYTES = 20 * 1024 * 1024
MAX_TOTAL_BYTES = 200 * 1024 * 1024
MAX_FILES = 5000
MAX_REGISTRY_KEYS = 5000
MAX_REGISTRY_DEPTH = 32
EXCERPT = 160
MASK = "«…»"

REG_SZ = 1
REG_EXPAND_SZ = 2
REG_BINARY = 3
REG_MULTI_SZ = 7

_ENV_VAR_RE = re.compile(r"%([^%]+)%")
_ENV_PREFIX_VARS: tuple[str, ...] = (
    "APPDATA",
    "LOCALAPPDATA",
    "TEMP",
    "TMP",
    "PROGRAMDATA",
    "USERPROFILE",
)
# Çökme dökümleri süreç belleğini içerir; gizlilik taramasında taranmaz (ADR 0044 §3).
_DUMP_SUFFIXES: frozenset[str] = frozenset({".dmp", ".mdmp", ".hdmp"})


@dataclass(frozen=True)
class ScanLimits:
    """Dosya taraması boyut ve adet sınırları."""

    max_file_bytes: int = MAX_FILE_BYTES
    max_total_bytes: int = MAX_TOTAL_BYTES
    max_files: int = MAX_FILES


@dataclass(frozen=True)
class ScanRoot:
    """Taranacak dosya kökü."""

    path: Path
    label: str = ""  # Boşsa ortam değişkeniyle kısaltılır (ör. %APPDATA%\Uygulama)
    only_since: bool = False  # True → yalnızca mtime >= since olan dosyalar (%TEMP%)


@dataclass(frozen=True)
class RegistryScanResult:
    """Kayıt defteri taraması sonucu."""

    keys_scanned: int = 0
    hits: tuple[StorageHit, ...] = ()
    skipped: tuple[str, ...] = ()


class ReadOnlyRegistryBackend(Protocol):
    """Yalnızca okuma yapan HKCU kayıt defteri arka ucu."""

    def enum_subkeys(self, path: str) -> Sequence[str]: ...

    def enum_values(self, path: str) -> Sequence[tuple[str, Any, int]]: ...


class WinRegReadOnlyBackend:
    """`winreg` yalnızca Windows'ta yüklenir ve yalnızca `KEY_READ` ile açılır; asla yazmaz."""

    @staticmethod
    def _winreg() -> Any:
        win32.require_windows("Kayıt defteri yalnızca Windows'ta okunabilir")
        return importlib.import_module("winreg")

    def enum_subkeys(self, path: str) -> list[str]:
        winreg = self._winreg()
        out: list[str] = []
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path, 0, winreg.KEY_READ) as key:
                index = 0
                while True:
                    try:
                        out.append(str(winreg.EnumKey(key, index)))
                        index += 1
                    except OSError:
                        break
        except FileNotFoundError:
            return []
        return out

    def enum_values(self, path: str) -> list[tuple[str, Any, int]]:
        winreg = self._winreg()
        out: list[tuple[str, Any, int]] = []
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path, 0, winreg.KEY_READ) as key:
                index = 0
                while True:
                    try:
                        name, value, reg_type = winreg.EnumValue(key, index)
                        out.append((str(name), value, int(reg_type)))
                        index += 1
                    except OSError:
                        break
        except FileNotFoundError:
            return []
        return out


def is_symlink_or_junction(path: Path) -> bool:
    """Sembolik bağlantı veya NTFS junction kontrolü (W4 kopya kuralı)."""
    return os.path.islink(path) or process.is_junction(path)


def shorten_path(path: Path | str, env: Mapping[str, str] | None = None) -> str:
    """Yolu bilinen ortam değişkeni önekiyle kısaltır (`%APPDATA%\\...`)."""
    env_map = os.environ if env is None else env
    env_fold = {k.casefold(): v for k, v in env_map.items() if v}
    raw = str(path)
    norm_path = raw.replace("/", "\\").rstrip("\\")
    folded_path = norm_path.casefold()
    candidates: list[tuple[int, int, str, str]] = []
    for order, var in enumerate(_ENV_PREFIX_VARS):
        val = env_fold.get(var.casefold())
        if not val:
            continue
        norm_prefix = val.replace("/", "\\").rstrip("\\")
        if not norm_prefix:
            continue
        candidates.append((len(norm_prefix), -order, var, norm_prefix))
    for _, _, var, norm_prefix in sorted(candidates, reverse=True):
        folded_prefix = norm_prefix.casefold()
        if folded_path == folded_prefix:
            return f"%{var}%"
        if folded_path.startswith(folded_prefix + "\\"):
            rest = norm_path[len(norm_prefix) + 1 :]
            return f"%{var}%\\{rest}"
    return raw


def _expand_template(template: str, app_name: str, env_fold: Mapping[str, str]) -> str | None:
    if not template or template.startswith(("\\\\", "//")):
        return None
    missing = False

    def _replace(match: re.Match[str]) -> str:
        nonlocal missing
        val = env_fold.get(match.group(1).casefold())
        if not val:
            missing = True
            return ""
        return val

    expanded = _ENV_VAR_RE.sub(_replace, template).replace("{app}", app_name)
    if missing or not expanded or expanded.startswith(("\\\\", "//")):
        return None
    if ".." in [p for p in re.split(r"[\\/]+", expanded) if p]:
        return None
    return expanded


def build_scan_roots(
    templates: Sequence[str],
    app_name: str,
    *,
    env: Mapping[str, str] | None = None,
    portable_dir: Path | None = None,
    include_temp: bool = True,
) -> list[ScanRoot]:
    """Yapılandırmadaki veri yollarını, taşınabilir kopyayı ve `%TEMP%` kökünü oluşturur."""
    if not app_name or ".." in PureWindowsPath(app_name).parts:
        raise ValueError(f"Geçersiz uygulama adı: {app_name!r}")
    env_map = os.environ if env is None else env
    env_fold = {k.casefold(): v for k, v in env_map.items() if v}
    roots: list[ScanRoot] = []
    seen: set[str] = set()

    def _add(target: Path, label: str, *, only_since: bool = False) -> None:
        key = str(target).replace("/", "\\").rstrip("\\").casefold()
        if not key or key in seen:
            return
        seen.add(key)
        roots.append(ScanRoot(path=target, label=label, only_since=only_since))

    for template in templates:
        expanded = _expand_template(template, app_name, env_fold)
        if expanded is None:
            continue
        target = Path(expanded.replace("\\", "/")) if os.sep == "/" else Path(expanded)
        if "%" in template:
            canonical_tpl = _ENV_VAR_RE.sub(lambda m: f"%{m.group(1).upper()}%", template)
            label = canonical_tpl.replace("{app}", app_name).replace("/", "\\").rstrip("\\")
        else:
            label = shorten_path(target, env_map)
        _add(target, label, only_since=False)

    if portable_dir is not None:
        # Kopya mtime'ı korur (copy2): uygulamanın kendi ikilileri taranmaz (onlar statik analizin işi, W7);
        # yalnızca koşu sırasında yazılan ya da değişen dosyalar taranır.
        _add(portable_dir, shorten_path(portable_dir, env_map), only_since=True)

    if include_temp:
        temp_raw = env_fold.get("temp") or env_fold.get("tmp")
        if temp_raw and not temp_raw.startswith(("\\\\", "//")):
            temp_path = Path(temp_raw.replace("\\", "/")) if os.sep == "/" else Path(temp_raw)
            _add(temp_path, "%TEMP%", only_since=True)

    return roots


def _normalize_hkcu_key(key: str) -> str:
    cleaned = key.strip().replace("/", "\\")
    folded = cleaned.casefold()
    for prefix in ("hkcu\\", "hkey_current_user\\"):
        if folded.startswith(prefix):
            cleaned = cleaned[len(prefix) :]
            break
    cleaned = cleaned.strip("\\")
    if not cleaned or ".." in cleaned.split("\\"):
        return ""
    return cleaned


def expand_registry_keys(templates: Sequence[str], app_name: str) -> list[str]:
    """`privacy_registry_keys` şablonlarını HKCU göreceli anahtar yollarına dönüştürür."""
    if not app_name or ".." in PureWindowsPath(app_name).parts:
        raise ValueError(f"Geçersiz uygulama adı: {app_name!r}")
    out: list[str] = []
    seen: set[str] = set()
    for template in templates:
        norm = _normalize_hkcu_key(template.replace("{app}", app_name))
        if not norm:
            continue
        folded = norm.casefold()
        if folded not in seen:
            seen.add(folded)
            out.append(norm)
    return out


def excerpt(text: str, start: int, end: int) -> str:
    """Eşleşmenin bulunduğu satırdan kısa alıntı; değer `«…»` ile maskelenir."""
    value = text[start:end]
    line_start = text.rfind("\n", 0, start) + 1
    line_end = text.find("\n", end)
    line_end = len(text) if line_end == -1 else line_end
    left = max(line_start, start - EXCERPT // 2)
    right = min(line_end, end + EXCERPT // 2)
    left_part = text[left:start].replace(value, MASK) if value else text[left:start]
    right_part = text[end:right].replace(value, MASK) if value else text[end:right]
    return (left_part + MASK + right_part).strip()


def _sanitize_context(left: str, right: str, value: str) -> str:
    if "\n" in left:
        left = left.rsplit("\n", 1)[-1]
    if "\x00" in left:
        left = left.rsplit("\x00", 1)[-1]
    if "\n" in right:
        right = right.split("\n", 1)[0]
    if "\x00" in right:
        right = right.split("\x00", 1)[0]
    left = left[-(EXCERPT // 2) :].replace(value, MASK)
    right = right[: EXCERPT // 2].replace(value, MASK)
    return (left + MASK + right).strip()


def _compile_needles(values: Iterable[str]) -> list[tuple[str, bytes, bytes]]:
    unique = tuple(dict.fromkeys(v for v in values if v))
    return [(v, v.encode("utf-8"), v.encode("utf-16-le")) for v in unique]


def _match_bytes_excerpt(data: bytes, value: str, utf8_needle: bytes, utf16_needle: bytes) -> str | None:
    for encoding, step, needle in (("utf-8", 1, utf8_needle), ("utf-16-le", 2, utf16_needle)):
        if not needle:
            continue
        pos = data.find(needle)
        if pos == -1:
            continue
        end = pos + len(needle)
        ctx = EXCERPT * step
        left_len = min(pos, ctx)
        left_len -= left_len % step
        right_len = min(len(data) - end, ctx)
        right_len -= right_len % step
        left_text = data[pos - left_len : pos].decode(encoding, errors="ignore").lstrip("\ufeff")
        right_text = data[end : end + right_len].decode(encoding, errors="ignore")
        return _sanitize_context(left_text, right_text, value)
    return None


def search_bytes(
    data: bytes,
    values: Iterable[str],
    *,
    path: str,
    store: StoreKind = "files",
    location: str = "",
    _compiled: Sequence[tuple[str, bytes, bytes]] | None = None,
) -> list[StorageHit]:
    """Ham baytlarda UTF-8 ve UTF-16LE olarak arar; eşleşme başına maskeli alıntı üretir."""
    needles = _compiled if _compiled is not None else _compile_needles(values)
    hits: list[StorageHit] = []
    for value, utf8_needle, utf16_needle in needles:
        found = _match_bytes_excerpt(data, value, utf8_needle, utf16_needle)
        if found is not None:
            hits.append(
                StorageHit(
                    value=value,
                    path=path,
                    store=store,
                    location=location,
                    excerpt=found,
                )
            )
    return hits


def _format_size_limit(size: int, limit: int) -> str:
    if limit >= 1024:
        return f"{size // 1024} KB > {limit // 1024} KB"
    return f"{size} bayt > {limit} bayt"


def _display_path(root_label: str, root_path: Path, target_path: Path) -> str:
    rel = target_path.relative_to(root_path)
    if not rel.parts:
        return root_label
    sep = "\\" if ("\\" in root_label or root_label.startswith("%")) else os.sep
    prefix = root_label.rstrip("\\/")
    joined = sep.join(rel.parts)
    return f"{prefix}{sep}{joined}"


def _read_bounded(path: Path, max_bytes: int) -> bytes | None:
    with path.open("rb") as fh:
        data = fh.read(max_bytes + 1)
    if len(data) > max_bytes:
        return None
    return data


def scan_files(
    roots: Sequence[ScanRoot | Path],
    values: Iterable[str],
    *,
    since: float | None = None,
    limits: ScanLimits | None = None,
    env: Mapping[str, str] | None = None,
    exclude_dirs: Sequence[Path] = (),
) -> StorageScan:
    """Verilen dosya köklerinde UTF-8 ve UTF-16LE bayt araması yapar.

    `exclude_dirs` altındaki dizinlere yürüyüşte girilmez (ör. `%TEMP%` altındaki Aegis koşu dizini).
    """
    lim = limits or ScanLimits()
    excluded = {os.path.normcase(os.path.abspath(d)) for d in exclude_dirs}
    needles = _compile_needles(values)
    if not needles:
        return StorageScan(supported=True)
    env_map = os.environ if env is None else env
    hits: list[StorageHit] = []
    skipped: list[str] = []
    seen_files: set[str] = set()
    files_scanned = 0
    bytes_scanned = 0

    def _scan_one(fpath: Path, display: str, *, only_since: bool) -> bool:
        """Tek dosyayı tarar; genel sınır nedeniyle tarama durmalıysa True döner."""
        nonlocal files_scanned, bytes_scanned
        if is_symlink_or_junction(fpath):
            skipped.append(f"{display}: sembolik bağlantı/junction atlandı")
            return False
        if fpath.suffix.lower() in _DUMP_SUFFIXES:
            return False
        try:
            st = os.lstat(fpath)
        except OSError as exc:
            skipped.append(f"{display}: okunamadı ({type(exc).__name__})")
            return False
        if not stat.S_ISREG(st.st_mode):
            return False
        if only_since and since is not None and st.st_mtime < since:
            return False
        file_key = str(fpath).casefold()
        if file_key in seen_files:
            return False
        seen_files.add(file_key)
        if files_scanned >= lim.max_files:
            skipped.append(f"{display}: dosya sayısı sınırı aşıldı ({lim.max_files})")
            return True
        if st.st_size > lim.max_file_bytes:
            skipped.append(f"{display}: {_format_size_limit(st.st_size, lim.max_file_bytes)}")
            return False
        if bytes_scanned >= lim.max_total_bytes:
            skipped.append(f"{display}: toplam tarama boyutu sınırı aşıldı")
            return True
        if bytes_scanned + st.st_size > lim.max_total_bytes:
            reason = _format_size_limit(bytes_scanned + st.st_size, lim.max_total_bytes)
            skipped.append(f"{display}: toplam boyut sınırı ({reason})")
            return False
        try:
            data = _read_bounded(fpath, lim.max_file_bytes)
        except OSError as exc:
            skipped.append(f"{display}: okunamadı ({type(exc).__name__})")
            return False
        if data is None:
            skipped.append(f"{display}: okuma sırasında dosya boyutu sınırı aşıldı")
            return False
        if bytes_scanned + len(data) > lim.max_total_bytes:
            skipped.append(f"{display}: toplam tarama boyutu sınırı aşıldı")
            return False
        files_scanned += 1
        bytes_scanned += len(data)
        hits.extend(search_bytes(data, (), path=display, store="files", _compiled=needles))
        return False

    for raw_root in roots:
        root = raw_root if isinstance(raw_root, ScanRoot) else ScanRoot(path=raw_root)
        root_label = (
            root.label.replace("/", "\\").rstrip("\\") if root.label else shorten_path(root.path, env_map)
        )
        if is_symlink_or_junction(root.path):
            skipped.append(f"{root_label}: sembolik bağlantı/junction atlandı")
            continue
        try:
            root_stat = os.lstat(root.path)
        except OSError:
            continue
        if stat.S_ISREG(root_stat.st_mode):
            if _scan_one(root.path, root_label, only_since=root.only_since):
                break
            continue
        if not stat.S_ISDIR(root_stat.st_mode):
            continue
        limit_stopped = False
        for dirpath, dirnames, filenames in os.walk(root.path, topdown=True, followlinks=False):
            current_dir = Path(dirpath)
            dirnames.sort()
            filenames.sort()
            kept_dirs: list[str] = []
            for dname in dirnames:
                dpath = current_dir / dname
                if os.path.normcase(os.path.abspath(dpath)) in excluded:
                    continue
                if is_symlink_or_junction(dpath):
                    dlabel = _display_path(root_label, root.path, dpath)
                    skipped.append(f"{dlabel}: sembolik bağlantı/junction atlandı")
                    continue
                kept_dirs.append(dname)
            dirnames[:] = kept_dirs
            for fname in filenames:
                fpath = current_dir / fname
                if _scan_one(
                    fpath,
                    _display_path(root_label, root.path, fpath),
                    only_since=root.only_since,
                ):
                    limit_stopped = True
                    break
            if limit_stopped:
                break
        if limit_stopped:
            break

    return StorageScan(
        supported=True,
        files_scanned=files_scanned,
        bytes_scanned=bytes_scanned,
        skipped=tuple(skipped),
        hits=tuple(hits),
    )


def scan_registry(
    backend: ReadOnlyRegistryBackend,
    hkcu_keys: Sequence[str],
    values: Iterable[str],
) -> RegistryScanResult:
    """HKCU altındaki belirtilen anahtarları (alt anahtarlarıyla) salt okunur tarar."""
    unique_values = tuple(dict.fromkeys(v for v in values if v))
    if not unique_values or not hkcu_keys:
        return RegistryScanResult()
    automaton = AhoCorasick(unique_values)
    needles = _compile_needles(unique_values)
    hits: list[StorageHit] = []
    skipped: list[str] = []
    visited: set[str] = set()
    keys_scanned = 0
    stack: list[tuple[str, int]] = []

    for raw_key in reversed(hkcu_keys):
        norm = _normalize_hkcu_key(raw_key)
        if norm:
            stack.append((norm, 0))

    while stack:
        key_path, depth = stack.pop()
        folded = key_path.casefold()
        if folded in visited:
            continue
        visited.add(folded)
        display_key = f"HKCU\\{key_path}"
        if keys_scanned >= MAX_REGISTRY_KEYS:
            skipped.append(f"{display_key}: kayıt defteri anahtar sınırı aşıldı ({MAX_REGISTRY_KEYS})")
            break
        if depth > MAX_REGISTRY_DEPTH:
            skipped.append(f"{display_key}: kayıt defteri derinlik sınırı aşıldı ({MAX_REGISTRY_DEPTH})")
            continue
        try:
            reg_values = backend.enum_values(key_path)
        except OSError as exc:
            skipped.append(f"{display_key}: okunamadı ({type(exc).__name__})")
            continue
        keys_scanned += 1
        for val_name, val_data, val_type in reg_values:
            name_str = str(val_name)
            if val_type in (REG_SZ, REG_EXPAND_SZ) and isinstance(val_data, str):
                seen_val: set[str] = set()
                for match in automaton.find_all(val_data):
                    if match.value in seen_val:
                        continue
                    seen_val.add(match.value)
                    hits.append(
                        StorageHit(
                            value=match.value,
                            path=display_key,
                            store="registry",
                            location=name_str,
                            excerpt=excerpt(val_data, match.start, match.end),
                        )
                    )
            elif val_type == REG_MULTI_SZ:
                if isinstance(val_data, str):
                    items: Sequence[object] = (val_data,)
                elif isinstance(val_data, list | tuple):
                    items = val_data
                else:
                    items = ()
                seen_multi: set[str] = set()
                for item in items:
                    if not isinstance(item, str):
                        continue
                    for match in automaton.find_all(item):
                        if match.value in seen_multi:
                            continue
                        seen_multi.add(match.value)
                        hits.append(
                            StorageHit(
                                value=match.value,
                                path=display_key,
                                store="registry",
                                location=name_str,
                                excerpt=excerpt(item, match.start, match.end),
                            )
                        )
            elif val_type == REG_BINARY and isinstance(val_data, bytes | bytearray | memoryview):
                hits.extend(
                    search_bytes(
                        bytes(val_data),
                        (),
                        path=display_key,
                        store="registry",
                        location=name_str,
                        _compiled=needles,
                    )
                )
        try:
            subkeys = backend.enum_subkeys(key_path)
        except OSError as exc:
            skipped.append(f"{display_key}: alt anahtarlar okunamadı ({type(exc).__name__})")
            continue
        for sub in sorted(subkeys, reverse=True):
            if sub:
                stack.append((f"{key_path}\\{sub}", depth + 1))

    return RegistryScanResult(
        keys_scanned=keys_scanned,
        hits=tuple(hits),
        skipped=tuple(skipped),
    )
