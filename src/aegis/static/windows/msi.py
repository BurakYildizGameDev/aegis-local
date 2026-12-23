"""MSI kurucu analizi — tablolar, yükseltilmiş özel eylemler ve gömülü CAB (MSZIP, LZX; ADR 0045).

Saf Python (`olefile`, `zlib`, `struct`): Windows API'si kullanmaz, Linux'ta da aynı sonucu verir.
Hatalı veya bozuk MSI/CAB girdisi hiçbir zaman istisna fırlatmaz; neden `report.skipped` listesine
eklenir ve analiz sürer.
"""

from __future__ import annotations

import codecs
import io
import struct
import zlib
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

import olefile

from aegis.core.hints import StaticFinding, StaticLocation
from aegis.static.base import finding
from aegis.static.windows.lzx import LzxError
from aegis.static.windows.lzx import decompress as lzx_decompress
from aegis.static.windows.model import (
    MAX_CAB_MEMBERS,
    MAX_CAB_TOTAL_BYTES,
    ExtractedFile,
    MsiReport,
)

# MSI OLE akış adı kodlaması (msitools/libmsi ile aynı taban-64 tablosu)
_MSI_ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz._"
_MSI_PAIR_BASE = 0x3800
_MSI_PAIR_END = 0x4800
_MSI_SINGLE_BASE = 0x4800
_MSI_SINGLE_END = 0x4840
_MSI_TABLE_PREFIX = 0x4840

# _StringPool bayrakları ve _Columns sütun türü bitleri
_MSI_LONG_STRING_REFS = 0x8000
_MSITYPE_VALID = 0x0100
_MSITYPE_STRING = 0x0800
_MSITYPE_NULLABLE = 0x1000

# STATIC-WIN-015: yükseltilmiş özel eylem bayrakları ve çalıştırılabilir taban türleri
_CA_IN_SCRIPT = 0x400
_CA_NO_IMPERSONATE = 0x800
_CA_EXEC_BASE_TYPES = frozenset({1, 2, 5, 6, 17, 18, 21, 22, 34, 37, 38, 50, 53, 54})
_TARGET_EXCERPT_LIMIT = 200

# CAB biçimi sabitleri ([MS-CAB])
_CAB_MAGIC = b"MSCF"
_CAB_HEADER_SIZE = 36
_CFHDR_PREV_CABINET = 0x0001
_CFHDR_NEXT_CABINET = 0x0002
_CFHDR_RESERVE_PRESENT = 0x0004
_CAB_ATTR_UTF8 = 0x0080
_CAB_COMP_NONE = 0
_CAB_COMP_MSZIP = 1
_CAB_COMP_QUANTUM = 2
_CAB_COMP_LZX = 3
_MSZIP_MAGIC = b"CK"
_MSZIP_WINDOW = 32 * 1024

MsiCell = str | int | None


@dataclass(frozen=True)
class _ColumnDef:
    number: int
    name: str
    col_type: int


@dataclass(frozen=True)
class _CabFolder:
    data_offset: int
    block_count: int
    comp_type: int
    window_bits: int  # yalnız LZX


@dataclass(frozen=True)
class _CabFile:
    size: int
    folder_offset: int
    folder_index: int
    name: str


def decode_stream_name(name: str) -> str:
    """MSI OLE akış adını çözer.

    0x3800–0x47FF aralığı iki 6-bit karakter (düşük 6 bit önce), 0x4800–0x483F tek 6-bit karakter,
    0x4840 ise tablo öneki `'!'` olarak çözülür; diğer karakterler olduğu gibi korunur.
    """
    out: list[str] = []
    for ch in name:
        code = ord(ch)
        if _MSI_PAIR_BASE <= code < _MSI_PAIR_END:
            val = code - _MSI_PAIR_BASE
            out.append(_MSI_ALPHABET[val & 0x3F])
            out.append(_MSI_ALPHABET[(val >> 6) & 0x3F])
        elif _MSI_SINGLE_BASE <= code < _MSI_SINGLE_END:
            out.append(_MSI_ALPHABET[code - _MSI_SINGLE_BASE])
        elif code == _MSI_TABLE_PREFIX:
            out.append("!")
        else:
            out.append(ch)
    return "".join(out)


def _resolve_codepage(codepage: int) -> str:
    """MSI kod sayfasını Python kodlayıcı adına çevirir (65001 → utf-8, bilinmeyen → cp1252)."""
    if codepage == 65001:
        return "utf-8"
    if codepage == 0:
        return "cp1252"
    candidate = f"cp{codepage}"
    try:
        codecs.lookup(candidate)
    except LookupError:
        return "cp1252"
    return candidate


def _read_uint(data: bytes, offset: int, size: int) -> int:
    return int.from_bytes(data[offset : offset + size], "little")


def _parse_string_pool(
    pool_data: bytes,
    string_data: bytes,
    rel_path: str,
    skipped: list[str],
) -> tuple[dict[int, str], int]:
    """`_StringPool` ve `_StringData` akışlarını ayrıştırır."""
    if len(pool_data) < 4:
        skipped.append(f"{rel_path}: _StringPool başlığı eksik")
        return {}, 2

    codepage = _read_uint(pool_data, 0, 2)
    flags = _read_uint(pool_data, 2, 2)
    str_ref_size = 3 if (flags & _MSI_LONG_STRING_REFS) else 2
    encoding = _resolve_codepage(codepage)

    strings: dict[int, str] = {}
    pool_pos = 4
    data_pos = 0
    string_id = 1
    pool_len = len(pool_data)
    data_len = len(string_data)

    while pool_pos + 4 <= pool_len:
        length = _read_uint(pool_data, pool_pos, 2)
        refcount = _read_uint(pool_data, pool_pos + 2, 2)
        pool_pos += 4

        if length == 0 and refcount == 0:
            string_id += 1
            continue

        if length == 0:
            # Uzun dizge: sonraki 4 baytlık girdi 32 bit uzunluğu taşır
            if pool_pos + 4 > pool_len:
                skipped.append(f"{rel_path}: _StringPool uzun dizge girdisi kesik")
                break
            long_len = _read_uint(pool_data, pool_pos, 4)
            pool_pos += 4
            if data_pos + long_len > data_len:
                skipped.append(f"{rel_path}: _StringData kesik")
                break
            raw = string_data[data_pos : data_pos + long_len]
            data_pos += long_len
            strings[string_id] = raw.decode(encoding, errors="replace")
            string_id += 2
            continue

        if data_pos + length > data_len:
            skipped.append(f"{rel_path}: _StringData kesik")
            break
        raw = string_data[data_pos : data_pos + length]
        data_pos += length
        strings[string_id] = raw.decode(encoding, errors="replace")
        string_id += 1

    if pool_pos != pool_len:
        skipped.append(f"{rel_path}: _StringPool sonu hizasız")

    return strings, str_ref_size


def _parse_columns(
    columns_data: bytes,
    strings: Mapping[int, str],
    str_ref_size: int,
    rel_path: str,
    skipped: list[str],
) -> dict[str, list[_ColumnDef]]:
    """`_Columns` tablo akışından tüm tabloların sütun sırasını ve türlerini okur."""
    row_width = 2 * str_ref_size + 4
    if not columns_data:
        return {}
    if len(columns_data) % row_width != 0:
        skipped.append(f"{rel_path}: _Columns tablosu bozuk veya kesik")
        return {}

    row_count = len(columns_data) // row_width
    off_table = 0
    off_number = row_count * str_ref_size
    off_name = off_number + row_count * 2
    off_type = off_name + row_count * str_ref_size

    tables: dict[str, list[_ColumnDef]] = {}
    for idx in range(row_count):
        table_id = _read_uint(columns_data, off_table + idx * str_ref_size, str_ref_size)
        raw_number = _read_uint(columns_data, off_number + idx * 2, 2)
        name_id = _read_uint(columns_data, off_name + idx * str_ref_size, str_ref_size)
        raw_type = _read_uint(columns_data, off_type + idx * 2, 2)

        table_name = strings.get(table_id)
        col_name = strings.get(name_id)
        if not table_name or not col_name or raw_number == 0 or raw_type == 0:
            continue
        tables.setdefault(table_name, []).append(
            _ColumnDef(number=raw_number - 0x8000, name=col_name, col_type=raw_type - 0x8000)
        )

    for cols in tables.values():
        cols.sort(key=lambda col: col.number)
    return tables


def _column_kind_and_width(col_type: int, str_ref_size: int) -> tuple[str, int]:
    """MSI sütun türünü ('binary', 'string', 'int2', 'int4') ve bayt genişliğini döndürür."""
    if (col_type & ~_MSITYPE_NULLABLE) == (_MSITYPE_STRING | _MSITYPE_VALID):
        return ("binary", 2)
    if col_type & _MSITYPE_STRING:
        return ("string", str_ref_size)
    if (col_type & 0x00FF) == 4:
        return ("int4", 4)
    return ("int2", 2)


class _MsiDatabase:
    """MSI tablo okuyucusu (`_StringPool`, `_StringData`, `_Columns` ve sütun-öncelikli tablolar)."""

    def __init__(
        self,
        ole: Any,
        stream_entries: Mapping[str, list[str]],
        strings: Mapping[int, str],
        str_ref_size: int,
        tables: Mapping[str, list[_ColumnDef]],
        rel_path: str,
        skipped: list[str],
    ) -> None:
        self._ole = ole
        self._stream_entries = stream_entries
        self._strings = strings
        self._str_ref_size = str_ref_size
        self._tables = tables
        self._rel_path = rel_path
        self._skipped = skipped

    def read_table(self, name: str) -> list[dict[str, MsiCell]]:
        """Belirtilen MSI tablosunu satır listesi olarak döndürür."""
        cols = self._tables.get(name)
        entry = self._stream_entries.get(f"!{name}")
        if not cols or entry is None:
            return []

        raw = _read_stream(self._ole, entry, name, self._rel_path, self._skipped)
        if not raw:
            return []

        specs = [(col.name, *_column_kind_and_width(col.col_type, self._str_ref_size)) for col in cols]
        row_width = sum(width for _, _, width in specs)
        if row_width <= 0 or len(raw) % row_width != 0:
            self._skipped.append(f"{self._rel_path}: {name} tablosu bozuk veya kesik")
            return []

        row_count = len(raw) // row_width
        rows: list[dict[str, MsiCell]] = [{} for _ in range(row_count)]

        col_offset = 0
        for col_name, kind, width in specs:
            for idx in range(row_count):
                val_raw = _read_uint(raw, col_offset + idx * width, width)
                cell: MsiCell
                if kind == "binary" or val_raw == 0:
                    cell = None
                elif kind == "string":
                    cell = self._strings.get(val_raw)
                elif kind == "int4":
                    cell = val_raw - 0x80000000
                else:
                    cell = val_raw - 0x8000
                rows[idx][col_name] = cell
            col_offset += row_count * width

        return rows


def _read_stream(
    ole: Any,
    entry: list[str],
    label: str,
    rel_path: str,
    skipped: list[str],
) -> bytes | None:
    """OLE akışını güvenli biçimde okur; kesik veya okunamayan akışı `skipped`'e yazar."""
    try:
        declared = int(ole.get_size(entry))
        stream = ole.openstream(entry)
        try:
            raw = bytes(stream.read())
        finally:
            stream.close()
    except Exception as exc:
        skipped.append(f"{rel_path}: {label} akışı okunamadı: {exc}")
        return None
    if len(raw) < declared:
        skipped.append(f"{rel_path}: {label} akışı kesik ({len(raw)}/{declared} bayt)")
        return None
    return raw


def _peek_magic(ole: Any, entry: list[str]) -> bytes:
    """Akışın ilk 4 baytını okur; hata durumunda boş bayt döndürür."""
    try:
        stream = ole.openstream(entry)
        try:
            return bytes(stream.read(4))
        finally:
            stream.close()
    except Exception:
        return b""


def _long_file_name(raw_name: str) -> str:
    """MSI `File.FileName` değerinden uzun dosya adını çıkarır (`kısa|uzun` → `uzun`)."""
    long_part = raw_name.split("|", 1)[-1]
    return long_part.replace("\\", "/").lstrip("/")


def _resolve_member_name(
    member_name: str,
    file_map: Mapping[str, str],
    file_map_lower: Mapping[str, str],
) -> str:
    mapped = file_map.get(member_name) or file_map_lower.get(member_name.lower())
    if mapped:
        return mapped
    return member_name.replace("\\", "/").lstrip("/")


def _evaluate_custom_action(
    rel_path: str,
    action: str,
    action_type: int,
    source: str,
    target: str,
) -> StaticFinding | None:
    """`STATIC-WIN-015`: NoImpersonate + InScript + çalıştırılabilir kaynak türü."""
    if not (
        (action_type & _CA_NO_IMPERSONATE)
        and (action_type & _CA_IN_SCRIPT)
        and (action_type & 0x3F) in _CA_EXEC_BASE_TYPES
    ):
        return None

    cmd = target[:_TARGET_EXCERPT_LIMIT]
    excerpt = cmd or source[:_TARGET_EXCERPT_LIMIT]
    cmd_text = f" Komut: {cmd}" if cmd else ""
    description = (
        f"MSI özel eylemi '{action}' (tür 0x{action_type:x}) kurulum sırasında "
        f"NoImpersonate + InScript bayraklarıyla SYSTEM yetkisiyle çalışır.{cmd_text}"
    )
    return finding(
        "STATIC-WIN-015",
        f"Yükseltilmiş MSI özel eylemi: {action}",
        description,
        StaticLocation(file=rel_path, element=f"CustomAction {action}", excerpt=excerpt),
        cwe="CWE-250",
    )


def extract_cab(
    data: bytes,
    rel_path: str,
    *,
    cab_name: str = "",
    file_name_map: Mapping[str, str] | None = None,
    max_members: int | None = None,
    max_total_bytes: int | None = None,
    deadline: float = float("inf"),
) -> tuple[list[ExtractedFile], list[str]]:
    """Microsoft CAB (`MSCF`) akışını bellekte açar (sıkıştırmasız 0, MSZIP 1 ve LZX 3).

    Boyut ve üye sınırları ayırmadan önce denetlenir; Quantum veya bozuk başlıklar
    istisna yerine `skipped` mesajı üretir.
    """
    member_limit = MAX_CAB_MEMBERS if max_members is None else max_members
    byte_limit = MAX_CAB_TOTAL_BYTES if max_total_bytes is None else max_total_bytes
    prefix = f"{rel_path}: {cab_name}" if cab_name else rel_path
    skipped: list[str] = []

    if len(data) < _CAB_HEADER_SIZE or data[:4] != _CAB_MAGIC:
        skipped.append(f"{prefix}: geçerli CAB başlığı değil")
        return [], skipped

    (
        _magic,
        _res1,
        cab_size_raw,
        _res2,
        coff_files_raw,
        _res3,
        _ver_minor,
        _ver_major,
        folder_count_raw,
        file_count_raw,
        flags_raw,
        _set_id,
        _cab_index,
    ) = struct.unpack_from("<4sIIIIIBBHHHHH", data, 0)
    cab_size = int(cab_size_raw)
    coff_files = int(coff_files_raw)
    folder_count = int(folder_count_raw)
    file_count = int(file_count_raw)
    flags = int(flags_raw)

    if cab_size < _CAB_HEADER_SIZE or cab_size > len(data):
        skipped.append(f"{prefix}: CAB boyutu tutarsız ({cab_size} / {len(data)} bayt)")
        return [], skipped

    if file_count > member_limit:
        skipped.append(f"{prefix}: CAB üye sayısı sınırı aşıldı ({file_count} > {member_limit})")
        return [], skipped

    pos = _CAB_HEADER_SIZE
    cb_folder_res = 0
    cb_data_res = 0

    if flags & _CFHDR_RESERVE_PRESENT:
        if pos + 4 > cab_size:
            skipped.append(f"{prefix}: CAB ayrılmış başlık alanı kesik")
            return [], skipped
        cb_header_res_raw, cb_folder_res_raw, cb_data_res_raw = struct.unpack_from("<HBB", data, pos)
        cb_folder_res = int(cb_folder_res_raw)
        cb_data_res = int(cb_data_res_raw)
        pos += 4 + int(cb_header_res_raw)
        if pos > cab_size:
            skipped.append(f"{prefix}: CAB ayrılmış başlık alanı sınır dışı")
            return [], skipped

    if flags & _CFHDR_PREV_CABINET:
        for _ in range(2):
            nul = data.find(b"\x00", pos, cab_size)
            if nul < 0:
                skipped.append(f"{prefix}: CAB önceki cilt adı kesik")
                return [], skipped
            pos = nul + 1

    if flags & _CFHDR_NEXT_CABINET:
        for _ in range(2):
            nul = data.find(b"\x00", pos, cab_size)
            if nul < 0:
                skipped.append(f"{prefix}: CAB sonraki cilt adı kesik")
                return [], skipped
            pos = nul + 1

    folder_entry_size = 8 + cb_folder_res
    if pos + folder_count * folder_entry_size > cab_size:
        skipped.append(f"{prefix}: CAB klasör tablosu kesik")
        return [], skipped

    folders: list[_CabFolder] = []
    for _ in range(folder_count):
        coff_start_raw, c_data_raw, type_comp_raw = struct.unpack_from("<IHH", data, pos)
        pos += folder_entry_size
        type_comp = int(type_comp_raw)
        folders.append(
            _CabFolder(int(coff_start_raw), int(c_data_raw), type_comp & 0x000F, type_comp >> 8 & 0x1F)
        )

    if file_count == 0:
        return [], skipped

    if coff_files < _CAB_HEADER_SIZE or coff_files >= cab_size:
        skipped.append(f"{prefix}: CAB dosya tablosu ofseti geçersiz ({coff_files})")
        return [], skipped

    pos = coff_files
    cab_files: list[_CabFile] = []
    declared_total = 0

    for _ in range(file_count):
        if pos + 16 > cab_size:
            skipped.append(f"{prefix}: CAB dosya girdisi kesik")
            return [], skipped
        cb_file_raw, uoff_raw, i_folder_raw, _date, _time, attribs_raw = struct.unpack_from(
            "<IIHHHH", data, pos
        )
        cb_file = int(cb_file_raw)
        uoff_start = int(uoff_raw)
        i_folder = int(i_folder_raw)
        attribs = int(attribs_raw)
        pos += 16

        nul = data.find(b"\x00", pos, cab_size)
        if nul < 0:
            skipped.append(f"{prefix}: CAB dosya adı kesik")
            return [], skipped
        raw_name = data[pos:nul]
        pos = nul + 1

        name_enc = "utf-8" if (attribs & _CAB_ATTR_UTF8) else "cp1252"
        member_name = raw_name.decode(name_enc, errors="replace")

        declared_total += cb_file
        if declared_total > byte_limit:
            skipped.append(
                f"{prefix}: CAB toplam açılmış boyut sınırı aşıldı ({declared_total} > {byte_limit})"
            )
            return [], skipped

        if i_folder >= 0xFFFD:
            skipped.append(f"{prefix}: çok ciltli CAB üyesi desteklenmiyor ({member_name})")
            continue
        if i_folder >= folder_count:
            skipped.append(f"{prefix}: geçersiz CAB klasör dizini ({i_folder})")
            return [], skipped
        if uoff_start + cb_file > byte_limit:
            skipped.append(f"{prefix}: CAB dosya ofseti boyut sınırını aşıyor ({member_name})")
            return [], skipped

        cab_files.append(_CabFile(cb_file, uoff_start, i_folder, member_name))

    fmap = dict(file_name_map) if file_name_map else {}
    fmap_lower = {k.lower(): v for k, v in fmap.items()}

    files_by_folder: dict[int, list[_CabFile]] = {}
    for cf in cab_files:
        files_by_folder.setdefault(cf.folder_index, []).append(cf)

    extracted: list[ExtractedFile] = []
    extracted_bytes = 0
    block_hdr_size = 8 + cb_data_res

    for folder_idx in sorted(files_by_folder):
        folder = folders[folder_idx]
        folder_files = files_by_folder[folder_idx]

        if folder.comp_type == _CAB_COMP_QUANTUM:
            skipped.append(f"{prefix}: Quantum sıkıştırma desteklenmiyor")
            continue
        if folder.comp_type not in (_CAB_COMP_NONE, _CAB_COMP_MSZIP, _CAB_COMP_LZX):
            skipped.append(f"{prefix}: desteklenmeyen CAB sıkıştırma türü ({folder.comp_type})")
            continue

        if folder.block_count > 0 and folder.data_offset >= cab_size:
            skipped.append(f"{prefix}: CAB veri bloğu ofseti geçersiz ({folder.data_offset})")
            continue

        blocks: list[bytes] = []
        history = b""
        lzx_size = 0
        bpos = folder.data_offset
        folder_ok = True

        for _ in range(folder.block_count):
            if bpos + block_hdr_size > cab_size:
                skipped.append(f"{prefix}: CAB veri bloğu başlığı kesik")
                folder_ok = False
                break
            _csum, cb_data_raw, cb_uncomp_raw = struct.unpack_from("<IHH", data, bpos)
            cb_data = int(cb_data_raw)
            cb_uncomp = int(cb_uncomp_raw)
            bpos += block_hdr_size

            if bpos + cb_data > cab_size:
                skipped.append(f"{prefix}: CAB veri bloğu boyutu akış sınırını aşıyor")
                folder_ok = False
                break
            if extracted_bytes + cb_uncomp > byte_limit:
                skipped.append(f"{prefix}: CAB açılmış boyut sınırı aşıldı")
                folder_ok = False
                break

            payload = data[bpos : bpos + cb_data]
            bpos += cb_data

            if folder.comp_type == _CAB_COMP_LZX:  # tek akış: bloklar birleştirilip sonda açılır
                blocks.append(payload)
                lzx_size += cb_uncomp
                extracted_bytes += cb_uncomp
                continue
            if folder.comp_type == _CAB_COMP_NONE:
                if cb_data != cb_uncomp:
                    skipped.append(
                        f"{prefix}: sıkıştırılmamış CAB bloğu boyut uyuşmazlığı ({cb_data} != {cb_uncomp})"
                    )
                    folder_ok = False
                    break
                chunk = payload
            else:
                if len(payload) < 2 or payload[:2] != _MSZIP_MAGIC:
                    skipped.append(f"{prefix}: geçersiz MSZIP blok imzası")
                    folder_ok = False
                    break
                try:
                    decomp = zlib.decompressobj(-15, zdict=history) if history else zlib.decompressobj(-15)
                    chunk = decomp.decompress(payload[2:], cb_uncomp + 1)
                    if decomp.unconsumed_tail or len(chunk) > cb_uncomp:
                        skipped.append(f"{prefix}: MSZIP bloğu beyan edilen boyutu aşıyor")
                        folder_ok = False
                        break
                    chunk += decomp.flush()
                except zlib.error as exc:
                    skipped.append(f"{prefix}: MSZIP açma hatası: {exc}")
                    folder_ok = False
                    break
                if len(chunk) != cb_uncomp:
                    skipped.append(f"{prefix}: MSZIP açılmış boyut uyuşmazlığı ({len(chunk)} != {cb_uncomp})")
                    folder_ok = False
                    break
                history = (
                    chunk[-_MSZIP_WINDOW:]
                    if len(chunk) >= _MSZIP_WINDOW
                    else (history + chunk)[-_MSZIP_WINDOW:]
                )

            extracted_bytes += len(chunk)
            blocks.append(chunk)

        if not folder_ok:
            continue

        folder_buf = b"".join(blocks)
        if folder.comp_type == _CAB_COMP_LZX:
            try:
                folder_buf = lzx_decompress(folder_buf, lzx_size, folder.window_bits, deadline)
            except LzxError as exc:
                skipped.append(f"{prefix}: LZX açma hatası: {exc}")
                continue
        folder_len = len(folder_buf)

        for cf in folder_files:
            end = cf.folder_offset + cf.size
            if end > folder_len:
                skipped.append(f"{prefix}: CAB dosya boyutu klasör verisini aşıyor ({cf.name})")
                continue
            mapped_name = _resolve_member_name(cf.name, fmap, fmap_lower)
            extracted.append(
                ExtractedFile(
                    rel_path=f"{rel_path}!/{mapped_name}",
                    data=folder_buf[cf.folder_offset : end],
                )
            )

    return extracted, skipped


def _analyze_ole(ole: Any, rel_path: str, report: MsiReport, deadline: float) -> None:
    raw_entries: list[list[str]] = ole.listdir(streams=True, storages=False)
    stream_entries: dict[str, list[str]] = {}
    for entry in raw_entries:
        decoded = (
            decode_stream_name(entry[0])
            if len(entry) == 1
            else "/".join(decode_stream_name(part) for part in entry)
        )
        stream_entries[decoded] = entry

    pool_entry = stream_entries.get("!_StringPool")
    data_entry = stream_entries.get("!_StringData")
    cols_entry = stream_entries.get("!_Columns")

    strings: dict[int, str] = {}
    str_ref_size = 2
    tables: dict[str, list[_ColumnDef]] = {}

    if pool_entry is not None and data_entry is not None:
        pool_bytes = _read_stream(ole, pool_entry, "_StringPool", rel_path, report.skipped)
        data_bytes = _read_stream(ole, data_entry, "_StringData", rel_path, report.skipped)
        if pool_bytes is not None and data_bytes is not None:
            strings, str_ref_size = _parse_string_pool(pool_bytes, data_bytes, rel_path, report.skipped)
            seen_strings: set[str] = set()
            for sid in sorted(strings):
                text = strings[sid]
                if text and text not in seen_strings:
                    seen_strings.add(text)
                    report.strings.append(text)
    else:
        report.skipped.append(f"{rel_path}: MSI dizge havuzu (_StringPool/_StringData) bulunamadı")

    if cols_entry is not None and strings:
        cols_bytes = _read_stream(ole, cols_entry, "_Columns", rel_path, report.skipped)
        if cols_bytes is not None:
            tables = _parse_columns(cols_bytes, strings, str_ref_size, rel_path, report.skipped)

    db = _MsiDatabase(ole, stream_entries, strings, str_ref_size, tables, rel_path, report.skipped)

    # Property tablosu
    for row in db.read_table("Property"):
        prop = row.get("Property")
        val = row.get("Value")
        if isinstance(prop, str) and prop and isinstance(val, str):
            report.properties[prop] = val
    report.product_name = report.properties.get("ProductName")
    report.product_version = report.properties.get("ProductVersion")
    report.manufacturer = report.properties.get("Manufacturer")

    # CustomAction tablosu ve STATIC-WIN-015
    for row in db.read_table("CustomAction"):
        action = row.get("Action")
        action_type = row.get("Type")
        if not isinstance(action, str) or not isinstance(action_type, int):
            continue
        raw_source = row.get("Source")
        raw_target = row.get("Target")
        source = raw_source if isinstance(raw_source, str) else ""
        target = raw_target if isinstance(raw_target, str) else ""
        report.custom_actions.append((action, action_type, source, target))
        hit = _evaluate_custom_action(rel_path, action, action_type, source, target)
        if hit is not None:
            report.findings.append(hit)

    # File tablosu: CAB üye anahtarı → gerçek uzun dosya adı
    file_name_map: dict[str, str] = {}
    for row in db.read_table("File"):
        key = row.get("File")
        fname = row.get("FileName")
        if isinstance(key, str) and key and isinstance(fname, str) and fname:
            file_name_map[key] = _long_file_name(fname)

    # Media tablosu: '#' öneki gömülü CAB akışlarını gösterir
    media_cabs: set[str] = set()
    for row in db.read_table("Media"):
        cab = row.get("Cabinet")
        if isinstance(cab, str) and cab.startswith("#") and len(cab) > 1:
            media_cabs.add(cab[1:].lower())
        elif isinstance(cab, str) and cab:
            report.skipped.append(f"{rel_path}: MSI dışındaki CAB incelenmedi ({cab})")

    remaining_members = MAX_CAB_MEMBERS
    remaining_bytes = MAX_CAB_TOTAL_BYTES
    found_media_cabs: set[str] = set()

    for stream_name in sorted(stream_entries):
        if stream_name.startswith(("!", "\x05")):
            continue
        entry = stream_entries[stream_name]
        is_media_cab = stream_name.lower() in media_cabs
        if not is_media_cab and _peek_magic(ole, entry) != _CAB_MAGIC:
            continue
        if is_media_cab:
            found_media_cabs.add(stream_name.lower())

        cab_bytes = _read_stream(ole, entry, stream_name, rel_path, report.skipped)
        if cab_bytes is None:
            continue
        extracted, cab_skipped = extract_cab(
            cab_bytes,
            rel_path,
            cab_name=stream_name,
            file_name_map=file_name_map,
            max_members=remaining_members,
            max_total_bytes=remaining_bytes,
            deadline=deadline,
        )
        report.files.extend(extracted)
        report.skipped.extend(cab_skipped)
        remaining_members = max(0, remaining_members - len(extracted))
        remaining_bytes = max(0, remaining_bytes - sum(len(item.data) for item in extracted))

    for missing in sorted(media_cabs - found_media_cabs):
        report.skipped.append(f"{rel_path}: gömülü CAB akışı bulunamadı ({missing})")


def analyze_msi(data: bytes, rel_path: str, deadline: float = float("inf")) -> MsiReport:
    """MSI kurucusunu bellekten ayrıştırır; tabloları, bulguları ve gömülü CAB dosyalarını döndürür."""
    report = MsiReport(rel_path=rel_path)
    if not data:
        report.skipped.append(f"{rel_path}: boş MSI dosyası")
        return report

    try:
        with olefile.OleFileIO(io.BytesIO(data)) as ole:
            _analyze_ole(ole, rel_path, report, deadline)
    except Exception as exc:
        report.skipped.append(f"{rel_path}: MSI/OLE ayrıştırılamadı: {exc}")
    return report
