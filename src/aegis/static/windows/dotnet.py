"""Windows .NET (CLR) derleme ve tek dosya paketi statik analizi — ADR 0045.

`dnfile` ile CLR üst verilerini okur (`Assembly`, `CustomAttribute`, `#US` kullanıcı dizgeleri) ve
.NET tek dosya paket (single-file bundle) gömülü girdilerini bellekte çıkarır.
"""

from __future__ import annotations

import struct
import zlib
from pathlib import PurePosixPath
from typing import Any

from aegis.core.hints import StaticLocation
from aegis.static.base import finding
from aegis.static.windows.model import (
    MAX_BUNDLE_ENTRY_BYTES,
    MAX_STRINGS,
    DotnetReport,
    ExtractedFile,
)

# .NET tek dosya paketi 32 baytlık imzası (SHA-256(".net core bundle"), ADR 0045 §7)
BUNDLE_SIGNATURE = bytes.fromhex("8b1202b96a612038727b930214d7a03213f5b9e6efae3318ee3b2dce24b36aae")

# (W9b) Bir kez ayrıştırılmış derleme: (dnfile.dnPE ya da None, hata metni ya da None). `analyze_dotnet`,
# `assembly_refs` ve `il.extract` aynı ayrıştırmayı paylaşır; önceden her derleme üç kez ayrıştırılıyordu.
# `close` çağrılmaz: bellekten açılan pefile nesnesinde yalnızca `gc.collect()` çalıştırır (`pe.analyze_pe`).
Loaded = tuple[Any, str | None]


def load(data: bytes) -> Loaded:
    try:
        import dnfile

        dn_pe: Any = dnfile.dnPE  # dnfile türsüz
        return dn_pe(data=data), None
    except Exception as exc:
        return None, f"{type(exc).__name__}: {exc}"


_DEBUGGABLE_NAMESPACE = "System.Diagnostics"
_DEBUGGABLE_NAME = "DebuggableAttribute"
_DISABLE_OPTIMIZATIONS = 0x100
_CUSTOM_ATTR_PROLOG = 0x0001


def decode_debuggable_blob(blob: bytes) -> bool:
    """`DebuggableAttribute` değer bloğunu çözer; JIT iyileştirmesi kapalıysa True döndürür.

    ECMA-335 II.23.3 uyarınca öznitelik bloğu `0x0001` prologu ile başlar, ardından iki kurucu
    biçiminden biri gelir:
    - `DebuggableAttribute(DebuggingModes)` → 1 adet int32 (`& 0x100` DisableOptimizations),
      standart 8 bayt (`prolog` + `int32` + `NumNamed`).
    - `DebuggableAttribute(bool isJITTrackingEnabled, bool isJITOptimizerDisabled)` → 2 adet bool
      (ikincisi doğruysa True), standart 6 bayt (`prolog` + `bool` + `bool` + `NumNamed`).
    """
    if len(blob) < 4:
        return False
    prolog = int(struct.unpack_from("<H", blob, 0)[0])
    if prolog != _CUSTOM_ATTR_PROLOG:
        return False
    if len(blob) >= 8:
        modes = int(struct.unpack_from("<I", blob, 2)[0])
        return bool(modes & _DISABLE_OPTIMIZATIONS)
    if len(blob) == 6:
        # Standart 2-bool kurucu biçimi: 01 00 <bool> <bool> 00 00
        if blob[2] in (0, 1) and blob[3] in (0, 1) and blob[4:6] == b"\x00\x00":
            return blob[3] == 1
        # NumNamed olmadan verilen 6 baytlık (prolog + int32) bloklar için yedek
        modes = int(struct.unpack_from("<I", blob, 2)[0])
        return bool(modes & _DISABLE_OPTIMIZATIONS)
    if len(blob) == 4:
        return bool(blob[3])
    return False


def analyze_dotnet(data: bytes, rel_path: str, loaded: Loaded | None = None) -> DotnetReport:
    """Bir .NET derlemesinin veya tek dosya paketinin statik analiz raporunu döndürür.

    CLR başlığı olmayan ikililer boş rapor üretir; ayrıştırma hataları yükseltilmez, `skipped`
    listesine yazılır.
    """
    report = DotnetReport(rel_path=rel_path)
    has_bundle = _extract_bundle(data, rel_path, report)

    # PE başlığı olmayan ham tek dosya paket verisinde (ör. birim testleri) dnfile çalıştırma
    if has_bundle and not data.startswith(b"MZ"):
        return report

    dn, error = load(data) if loaded is None else loaded
    if dn is None:
        report.skipped.append(f"{rel_path}: .NET ayrıştırma hatası: {error}")
        return report

    try:
        net: Any = getattr(dn, "net", None)
        if net is None:
            return report

        mdtables: Any = getattr(net, "mdtables", None)
        if mdtables is not None:
            _parse_assembly_and_attributes(mdtables, rel_path, report)

        _collect_user_strings(dn, net, report)
    except Exception as exc:
        report.skipped.append(f"{rel_path}: CLR üst veri okuma hatası: {type(exc).__name__}: {exc}")

    return report


def assembly_refs(data: bytes, loaded: Loaded | None = None) -> list[str]:
    """(W9) CLR AssemblyRef adları; bozuk ya da .NET olmayan görüntüde boş liste."""
    dn = (load(data) if loaded is None else loaded)[0]
    try:
        table = getattr(getattr(getattr(dn, "net", None), "mdtables", None), "AssemblyRef", None)
        rows = getattr(table, "rows", ()) if table is not None else ()
        return [str(row.Name.value) for row in rows if getattr(row, "Name", None) is not None]
    except Exception:
        return []


# ---------------------------------------------------------------- CLR üst verisi
def _dn_str(value: Any) -> str | None:
    if value is None:
        return None
    if hasattr(value, "value"):
        value = value.value
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    if isinstance(value, str):
        return value
    return str(value)


def _dn_bytes(value: Any) -> bytes | None:
    if value is None:
        return None
    if isinstance(value, (bytes, bytearray)):
        return bytes(value)
    if isinstance(value, memoryview):
        return value.tobytes()
    for attr_name in ("item_data", "value", "data", "raw_data"):
        inner = getattr(value, attr_name, None)
        if isinstance(inner, (bytes, bytearray)):
            return bytes(inner)
    return None


def _is_assembly_parent(parent: Any, assembly_table: Any) -> bool:
    if parent is None:
        return False
    table = getattr(parent, "table", None)
    if assembly_table is not None and table is assembly_table:
        return True
    if getattr(table, "name", None) == "Assembly":
        return True
    row = getattr(parent, "row", None)
    return type(row).__name__ == "AssemblyRow"


def _declaring_type_name(attr_type: Any) -> tuple[str, str] | None:
    """CustomAttribute.Type (MemberRef → TypeRef/TypeDef) üzerinden `(namespace, name)` döndürür."""
    if attr_type is None:
        return None
    ctor = getattr(attr_type, "row", None)
    if ctor is None:
        return None
    cls_ref = getattr(ctor, "Class", None)
    if cls_ref is None:
        return None
    cls_row = getattr(cls_ref, "row", None)
    if cls_row is None:
        return None
    namespace = _dn_str(getattr(cls_row, "TypeNamespace", None)) or ""
    name = _dn_str(getattr(cls_row, "TypeName", None)) or ""
    return (namespace, name) if name else None


def _parse_assembly_and_attributes(mdtables: Any, rel_path: str, report: DotnetReport) -> None:
    assembly_table = getattr(mdtables, "Assembly", None)
    assembly_rows = getattr(assembly_table, "rows", None) or ()
    if assembly_rows:
        report.assembly_name = _dn_str(getattr(assembly_rows[0], "Name", None))

    ca_table = getattr(mdtables, "CustomAttribute", None)
    for row in getattr(ca_table, "rows", None) or ():
        if not _is_assembly_parent(getattr(row, "Parent", None), assembly_table):
            continue
        if _declaring_type_name(getattr(row, "Type", None)) != (
            _DEBUGGABLE_NAMESPACE,
            _DEBUGGABLE_NAME,
        ):
            continue
        blob = _dn_bytes(getattr(row, "Value", None))
        if blob is not None and decode_debuggable_blob(blob):
            report.findings.append(
                finding(
                    "STATIC-WIN-008",
                    "Debug yapılandırmasıyla derlenmiş .NET derlemesi",
                    "Derleme düzeyindeki DebuggableAttribute JIT iyileştirmesini kapatıyor "
                    "(DisableOptimizations) ve hata ayıklama bilgisi bırakıyor. Dağıtım için "
                    "Release yapılandırması ile derleyin.",
                    StaticLocation(file=rel_path, element="DebuggableAttribute"),
                    cwe="CWE-489",
                )
            )
            break


# ---------------------------------------------------------------- #US yığını
def _get_us_stream(net: Any) -> Any:
    us = getattr(net, "user_strings", None)
    if us is not None:
        return us
    md = getattr(net, "metadata", None)
    for stream in getattr(md, "streams_list", None) or ():
        name = _dn_str(getattr(getattr(stream, "struct", None), "Name", None))
        if name == "#US":
            return stream
    return None


def _get_us_raw_bytes(dn: Any, net: Any, us: Any, size: int) -> bytes | None:
    get_data_at = getattr(us, "get_data_at_offset", None)
    if callable(get_data_at):
        raw = get_data_at(0, size)
        if isinstance(raw, (bytes, bytearray)):
            return bytes(raw)

    raw_attr = getattr(us, "__data__", None)
    if isinstance(raw_attr, (bytes, bytearray)):
        return bytes(raw_attr)

    rva = getattr(us, "rva", None)
    if isinstance(rva, int) and rva > 0:
        raw = dn.get_data(rva, size)
        if isinstance(raw, (bytes, bytearray)):
            return bytes(raw)

    md_rva = getattr(getattr(net, "metadata", None), "rva", None)
    if not isinstance(md_rva, int) or md_rva <= 0:
        md_rva = getattr(getattr(net, "struct", None), "MetaDataRva", None)
    if not isinstance(md_rva, int) or md_rva <= 0:
        md_rva = getattr(
            getattr(getattr(net, "struct", None), "MetaData", None),
            "VirtualAddress",
            None,
        )
    st_off = getattr(getattr(us, "struct", None), "Offset", None)
    if isinstance(md_rva, int) and isinstance(st_off, int) and md_rva > 0:
        raw = dn.get_data(md_rva + st_off, size)
        if isinstance(raw, (bytes, bytearray)):
            return bytes(raw)
    return None


def _parse_us_heap(raw: bytes) -> list[str]:
    """ECMA-335 II.24.2.4 `#US` yığınından sırayla, tekrarsız ve boş olmayan dizgeleri çıkarır."""
    out: list[str] = []
    seen: set[str] = set()
    pos = 1  # 0. bayt boş dizge için ayrılmıştır
    end = len(raw)
    while pos < end and len(out) < MAX_STRINGS:
        b0 = raw[pos]
        if (b0 & 0x80) == 0:
            length = b0
            pos += 1
        elif (b0 & 0xC0) == 0x80:
            if pos + 2 > end:
                break
            length = ((b0 & 0x3F) << 8) | raw[pos + 1]
            pos += 2
        elif (b0 & 0xE0) == 0xC0:
            if pos + 4 > end:
                break
            length = ((b0 & 0x1F) << 24) | (raw[pos + 1] << 16) | (raw[pos + 2] << 8) | raw[pos + 3]
            pos += 4
        else:
            break

        if length == 0:
            continue
        if pos + length > end:
            break
        blob = raw[pos : pos + length]
        pos += length
        # Son tek bayt UTF-16 işaret baytıdır (0x00 veya 0x01)
        char_len = length & ~1
        if char_len == 0:
            continue
        text = blob[:char_len].decode("utf-16-le", errors="replace")
        if text and text not in seen:
            seen.add(text)
            out.append(text)
    return out


def _collect_user_strings(dn: Any, net: Any, report: DotnetReport) -> None:
    us = _get_us_stream(net)
    if us is None:
        return
    size_fn = getattr(us, "sizeof", None)
    size = int(size_fn()) if callable(size_fn) else int(getattr(getattr(us, "struct", None), "Size", 0) or 0)
    if size <= 1:
        return

    raw = _get_us_raw_bytes(dn, net, us, size)
    if raw is not None:
        report.user_strings = _parse_us_heap(raw)
        return

    # Yedek yol: doğrudan UserStringHeap.get(offset) yürüyüşü
    seen: set[str] = set()
    offset = 1
    while offset < size and len(report.user_strings) < MAX_STRINGS:
        item = us.get(offset)
        if item is None:
            offset += 1
            continue
        text = _dn_str(item)
        if text and text not in seen:
            seen.add(text)
            report.user_strings.append(text)
        step = getattr(item, "raw_size", None)
        if not isinstance(step, int) or step <= 0:
            raw_data = getattr(item, "raw_data", None)
            step = len(raw_data) if isinstance(raw_data, (bytes, bytearray)) and raw_data else 1
        offset += step


# ---------------------------------------------------------------- .NET tek dosya paketi
def _read_7bit_int(data: bytes, pos: int) -> tuple[int, int] | None:
    """7 bitlik kodlanmış uzunluk (BinaryReader.Read7BitEncodedInt) okur."""
    result = 0
    shift = 0
    end = len(data)
    while shift < 35:
        if pos >= end:
            return None
        byte = data[pos]
        pos += 1
        result |= (byte & 0x7F) << shift
        if (byte & 0x80) == 0:
            return result, pos
        shift += 7
    return None


def _read_lp_str(data: bytes, pos: int) -> tuple[str, int] | None:
    parsed = _read_7bit_int(data, pos)
    if parsed is None:
        return None
    length, pos = parsed
    if length < 0 or pos + length > len(data):
        return None
    return data[pos : pos + length].decode("utf-8", errors="replace"), pos + length


def _extract_bundle(data: bytes, rel_path: str, report: DotnetReport) -> bool:
    """Tek dosya paketi imzasını arar ve gömülü girdileri bellekte çıkarır.

    İmza bulunup başlık konumu 0'dan farklıysa (geçerli veya bozuk paket) True, değilse False döndürür.
    """
    sig_pos = data.find(BUNDLE_SIGNATURE)
    if sig_pos == -1:
        return False
    if sig_pos < 8:
        report.skipped.append(f"{rel_path}: tek dosya paket imzası başlık konumu için çok erken")
        return True

    header_offset = int(struct.unpack_from("<q", data, sig_pos - 8)[0])
    if header_offset == 0:
        # Standart .NET apphost: imza yer tutucu olarak 0 konumuyla bulunur, paket değildir.
        return False

    total_len = len(data)
    if header_offset < 0 or header_offset + 12 > total_len:
        report.skipped.append(f"{rel_path}: geçersiz tek dosya paket başlık konumu ({header_offset})")
        return True

    pos = header_offset
    major_raw, _minor_raw, file_count_raw = struct.unpack_from("<IIi", data, pos)
    major = int(major_raw)
    file_count = int(file_count_raw)
    pos += 12

    if major < 1 or file_count < 0:
        report.skipped.append(
            f"{rel_path}: geçersiz tek dosya paket başlığı (sürüm={major}, dosya={file_count})"
        )
        return True

    bundle_id = _read_lp_str(data, pos)
    if bundle_id is None:
        report.skipped.append(f"{rel_path}: tek dosya paket kimliği okunamadı")
        return True
    _, pos = bundle_id

    if major >= 2:
        if pos + 40 > total_len:
            report.skipped.append(f"{rel_path}: tek dosya paket v{major} üst verisi eksik")
            return True
        pos += 40

    entry_header_size = 25 if major >= 6 else 17
    min_entry_bytes = entry_header_size + 1  # en az 1 bayt yol uzunluğu
    if file_count > (total_len - pos) // min_entry_bytes:
        report.skipped.append(f"{rel_path}: tek dosya paket dosya sayısı ({file_count}) veri boyutunu aşıyor")
        return True

    for _ in range(file_count):
        if pos + entry_header_size > total_len:
            report.skipped.append(f"{rel_path}: tek dosya paket girdi tablosu kesilmiş")
            break
        if major >= 6:
            offset_raw, size_raw, comp_raw, _etype = struct.unpack_from("<qqqB", data, pos)
            offset = int(offset_raw)
            size = int(size_raw)
            compressed_size = int(comp_raw)
        else:
            offset_raw, size_raw, _etype = struct.unpack_from("<qqB", data, pos)
            offset = int(offset_raw)
            size = int(size_raw)
            compressed_size = 0
        pos += entry_header_size

        parsed_path = _read_lp_str(data, pos)
        if parsed_path is None:
            report.skipped.append(f"{rel_path}: tek dosya paket girdi yolu okunamadı")
            break
        raw_path, pos = parsed_path

        norm_path = raw_path.replace("\\", "/").lstrip("/")
        parts = PurePosixPath(norm_path).parts
        if not norm_path or ".." in parts or (parts and parts[0].endswith(":")):
            report.skipped.append(f"{rel_path}: geçersiz tek dosya paket yolu: {raw_path!r}")
            continue

        entry_rel = f"{rel_path}!/{norm_path}"
        if offset < 0 or size < 0 or compressed_size < 0:
            report.skipped.append(f"{entry_rel}: geçersiz girdi konumu veya boyutu")
            continue
        if size > MAX_BUNDLE_ENTRY_BYTES:
            report.skipped.append(
                f"{entry_rel}: girdi boyutu {MAX_BUNDLE_ENTRY_BYTES // (1024 * 1024)} MB sınırını aşıyor"
            )
            continue

        entry_bytes = _read_bundle_entry(data, offset, size, compressed_size, entry_rel, report)
        if entry_bytes is not None:
            report.bundle_entries.append(ExtractedFile(rel_path=entry_rel, data=entry_bytes))

    return True


def _read_bundle_entry(
    data: bytes,
    offset: int,
    size: int,
    compressed_size: int,
    entry_rel: str,
    report: DotnetReport,
) -> bytes | None:
    total_len = len(data)
    if compressed_size > 0:
        if offset + compressed_size > total_len:
            report.skipped.append(f"{entry_rel}: sıkıştırılmış girdi dosya sınırını aşıyor")
            return None
        raw_compressed = data[offset : offset + compressed_size]
        limit = min(size, MAX_BUNDLE_ENTRY_BYTES)
        try:
            decomp = zlib.decompressobj(-15)
            out = decomp.decompress(raw_compressed, limit + 1)
            if len(out) > limit or decomp.unconsumed_tail:
                report.skipped.append(f"{entry_rel}: açılmış boyut sınırı ({limit} bayt) aşıyor")
                return None
            out += decomp.flush()
        except zlib.error as exc:
            report.skipped.append(f"{entry_rel}: DEFLATE açma hatası: {exc}")
            return None
        if len(out) > limit or not decomp.eof:
            report.skipped.append(f"{entry_rel}: bozuk veya eksik DEFLATE verisi")
            return None
        return out

    if offset + size > total_len:
        report.skipped.append(f"{entry_rel}: girdi dosya sınırını aşıyor")
        return None
    return data[offset : offset + size]
