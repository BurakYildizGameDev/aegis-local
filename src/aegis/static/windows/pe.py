"""Windows PE (EXE/DLL) statik güvenlik analizi — ADR 0045 §3, §4, §7.

Saf Python (`pefile` + `asn1crypto`); işletim sisteminden bağımsızdır ve dosya çalıştırmaz.
Kurallar: STATIC-WIN-001, 002, 003, 004, 005, 006, 009, 010, 016.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import re
import struct
from collections.abc import Iterable
from typing import Any

import pefile
from asn1crypto import cms, core

from aegis.core.hints import StaticFinding, StaticLocation
from aegis.static.base import finding
from aegis.static.windows.model import MAX_PE_BYTES, PeReport
from aegis.static.windows.strings import extract_strings

# PE makine türleri (IMAGE_FILE_HEADER.Machine)
_MACHINES: dict[int, str] = {
    0x014C: "x86",
    0x8664: "x64",
    0xAA64: "arm64",
    0xA641: "arm64ec",
    0x01C4: "arm",
}

# IMAGE_FILE_HEADER.Characteristics bayrakları
_IMAGE_FILE_RELOCS_STRIPPED = 0x0001
_IMAGE_FILE_DLL = 0x2000

# IMAGE_OPTIONAL_HEADER.Magic
_PE32_PLUS_MAGIC = 0x020B

# IMAGE_OPTIONAL_HEADER.DllCharacteristics bayrakları
_DLLCHAR_HIGH_ENTROPY_VA = 0x0020
_DLLCHAR_DYNAMIC_BASE = 0x0040
_DLLCHAR_NX_COMPAT = 0x0100
_DLLCHAR_NO_SEH = 0x0400
_DLLCHAR_GUARD_CF = 0x4000

# IMAGE_LOAD_CONFIG_DIRECTORY.GuardFlags
_IMAGE_GUARD_CF_INSTRUMENTED = 0x00000100

# IMAGE_COR20_HEADER.Flags
_COMIMAGE_FLAGS_ILONLY = 0x00000001

# Yalnız gereken veri dizinleri ayrıştırılır (ADR 0045 §7)
_DIR_IMPORT = int(pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_IMPORT"])
_DIR_RESOURCE = int(pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_RESOURCE"])
_DIR_SECURITY = int(pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_SECURITY"])
_DIR_LOAD_CONFIG = int(pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_LOAD_CONFIG"])
_DIR_COM_DESCRIPTOR = int(pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_COM_DESCRIPTOR"])
_PARSE_DIRECTORIES: list[int] = [
    _DIR_IMPORT,
    _DIR_LOAD_CONFIG,
    _DIR_RESOURCE,
    _DIR_SECURITY,
    _DIR_COM_DESCRIPTOR,
]

_RT_MANIFEST = 24
_MAX_MANIFEST_BYTES = 1024 * 1024
_WIN_CERT_TYPE_PKCS_SIGNED_DATA = 2

# .NET tek dosya (single-file) paket başlığı imzası (32 bayt)
_BUNDLE_SIGNATURE: bytes = bytes.fromhex("8b1202b96a612038727b930214d7a03213f5b9e6efae3318ee3b2dce24b36aae")

# ADR 0045 §4 STATIC-WIN-009: sınır denetimi olmayan tehlikeli içe aktarmalar
DANGEROUS_IMPORTS: frozenset[str] = frozenset(
    {
        "strcpy",
        "strcat",
        "sprintf",
        "vsprintf",
        "gets",
        "wcscpy",
        "wcscat",
        "lstrcpyA",
        "lstrcpyW",
        "lstrcatA",
        "lstrcatW",
        "StrCpyA",
        "StrCpyW",
    }
)

# Authenticode zaman damgası öznitelikleri (PKCS#9 counterSignature ve MS RFC 3161)
_TIMESTAMP_OIDS: frozenset[str] = frozenset(
    {
        "1.2.840.113549.1.9.6",
        "1.3.6.1.4.1.311.3.3.1",
    }
)

_XML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
_REQUIRE_ADMIN_RE = re.compile(
    r"requestedExecutionLevel\b[^>]*\blevel\s*=\s*(['\"])requireAdministrator\1",
    re.IGNORECASE | re.DOTALL,
)


def analyze_pe(
    data: bytes,
    rel_path: str,
    *,
    today: dt.date,
    hardening: bool = True,
) -> PeReport:
    """Tek bir PE (EXE/DLL) ikilisini bellekten analiz eder; asla istisna fırlatmaz."""
    if len(data) > MAX_PE_BYTES:
        return PeReport(
            rel_path=rel_path,
            skipped=[f"{rel_path}: boyut sınırı aşıldı ({len(data)} > {MAX_PE_BYTES})"],
        )

    try:
        pe = pefile.PE(data=data, fast_load=True)
    except Exception as exc:
        return PeReport(rel_path=rel_path, skipped=[f"{rel_path}: PE ayrıştırılamadı ({exc})"])

    with contextlib.closing(pe):
        try:
            if not hasattr(pe, "FILE_HEADER") or not hasattr(pe, "OPTIONAL_HEADER"):
                return PeReport(rel_path=rel_path, skipped=[f"{rel_path}: eksik PE başlığı"])
            pe.parse_data_directories(directories=_PARSE_DIRECTORIES)
            file_chars = int(pe.FILE_HEADER.Characteristics)
            dll_chars = int(pe.OPTIONAL_HEADER.DllCharacteristics)
            magic = int(pe.OPTIONAL_HEADER.Magic)
            machine = _MACHINES.get(int(pe.FILE_HEADER.Machine), "")
        except Exception as exc:
            return PeReport(
                rel_path=rel_path,
                skipped=[f"{rel_path}: PE başlığı veya dizinleri ayrıştırılamadı ({exc})"],
            )

        is_dll = bool(file_chars & _IMAGE_FILE_DLL)
        is_exe = not is_dll

        com_dir = _data_directory(pe, _DIR_COM_DESCRIPTOR)
        is_dotnet = bool(com_dir is not None and int(com_dir.Size) > 0)
        il_only = _is_il_only(pe, com_dir) if is_dotnet else False
        company = _company_name(pe)

        sec_dir = _data_directory(pe, _DIR_SECURITY)
        signed = bool(sec_dir is not None and int(sec_dir.Size) > 0)
        has_bundle = _has_bundle(data)
        is_apphost = is_exe and not is_dotnet and b"hostfxr" in data

        findings: list[StaticFinding] = []
        skipped: list[str] = []

        if hardening:
            _check_hardening(
                pe,
                rel_path=rel_path,
                machine=machine,
                magic=magic,
                file_chars=file_chars,
                dll_chars=dll_chars,
                is_exe=is_exe,
                il_only=il_only,
                findings=findings,
            )

        if not signed:
            findings.append(
                finding(
                    "STATIC-WIN-006",
                    "İkili dijital olarak imzalanmamış",
                    "PE dosyasında Authenticode güvenlik dizini bulunmuyor; dağıtım sırasında "
                    "bütünlük ve yayıncı doğrulaması yapılamaz. Üretim ikililerini geçerli bir "
                    "kod imzalama sertifikasıyla imzalayın.",
                    StaticLocation(file=rel_path, element="Authenticode"),
                    cwe="CWE-345",
                )
            )
        else:
            _check_signature_expiry(data, sec_dir, rel_path, today, findings, skipped)

        if is_exe and any(_requires_admin(text) for text in _manifest_texts(pe)):
            findings.append(
                finding(
                    "STATIC-WIN-010",
                    "Uygulama yönetici ayrıcalığı istiyor (requireAdministrator)",
                    "Gömülü uygulama manifestinde requestedExecutionLevel "
                    'level="requireAdministrator" tanımlı; uygulama her başlatıldığında '
                    "yükseltilmiş haklarla çalışır ve olası bir güvenlik açığının etkisini "
                    "büyütür. Gerekmiyorsa asInvoker kullanın.",
                    StaticLocation(
                        file=rel_path,
                        element="manifest.requestedExecutionLevel",
                        excerpt='level="requireAdministrator"',
                    ),
                    cwe="CWE-250",
                )
            )

        return PeReport(
            rel_path=rel_path,
            machine=machine,
            is_dll=is_dll,
            is_dotnet=is_dotnet,
            il_only=il_only,
            is_apphost=is_apphost,
            company=company,
            signed=signed,
            has_bundle=has_bundle,
            findings=findings,
            strings=extract_strings(data),
            skipped=skipped,
        )


def _check_hardening(
    pe: Any,
    *,
    rel_path: str,
    machine: str,
    magic: int,
    file_chars: int,
    dll_chars: int,
    is_exe: bool,
    il_only: bool,
    findings: list[StaticFinding],
) -> None:
    has_dynamic_base = bool(dll_chars & _DLLCHAR_DYNAMIC_BASE)
    relocs_stripped = is_exe and bool(file_chars & _IMAGE_FILE_RELOCS_STRIPPED)

    # STATIC-WIN-001: ASLR
    if not has_dynamic_base:
        extra = (
            " Ayrıca yeniden konumlandırma tablosu silinmiş (/FIXED); /FIXED:NO kullanın."
            if relocs_stripped
            else ""
        )
        excerpt = f"DllCharacteristics=0x{dll_chars:04x}"
        if relocs_stripped:
            excerpt += "; RELOCS_STRIPPED"
        findings.append(
            finding(
                "STATIC-WIN-001",
                "ASLR etkin değil (DYNAMIC_BASE yok)",
                "İkili DYNAMIC_BASE bayrağı olmadan derlenmiş; yükleme adresi her çalıştırmada "
                "rastgeleleştirilmediği için bellek bozulması saldırılarında sabit adresler "
                f"kullanılabilir. Bağlayıcıda /DYNAMICBASE seçeneğini etkinleştirin.{extra}",
                StaticLocation(
                    file=rel_path,
                    element="DllCharacteristics.DYNAMIC_BASE",
                    excerpt=excerpt,
                ),
                cwe="CWE-693",
            )
        )
    elif relocs_stripped:
        findings.append(
            finding(
                "STATIC-WIN-001",
                "ASLR etkisiz (yeniden konumlandırma tablosu silinmiş)",
                "Çalıştırılabilir dosyada RELOCS_STRIPPED bayrağı ayarlı; yeniden konumlandırma "
                "bilgisi olmadığından işletim sistemi görüntüyü rastgele adrese taşıyamaz ve "
                "ASLR devre dışı kalır. /FIXED seçeneğini kaldırın ve /DYNAMICBASE ile derleyin.",
                StaticLocation(
                    file=rel_path,
                    element="FILE_HEADER.RELOCS_STRIPPED",
                    excerpt=f"Characteristics=0x{file_chars:04x}",
                ),
                cwe="CWE-693",
            )
        )

    # STATIC-WIN-002: Yüksek entropili ASLR (yalnız PE32+, DYNAMIC_BASE varken)
    if magic == _PE32_PLUS_MAGIC and has_dynamic_base and not (dll_chars & _DLLCHAR_HIGH_ENTROPY_VA):
        findings.append(
            finding(
                "STATIC-WIN-002",
                "Yüksek entropili ASLR etkin değil (HIGH_ENTROPY_VA yok)",
                "64 bit (PE32+) ikilide DYNAMIC_BASE var ancak HIGH_ENTROPY_VA eksik; adres "
                "alanı rastgeleleştirmesi 64 bit entropisinden tam yararlanamaz. Bağlayıcıda "
                "/HIGHENTROPYVA seçeneğini etkinleştirin.",
                StaticLocation(
                    file=rel_path,
                    element="DllCharacteristics.HIGH_ENTROPY_VA",
                    excerpt=f"DllCharacteristics=0x{dll_chars:04x}",
                ),
                cwe="CWE-693",
            )
        )

    # STATIC-WIN-003: DEP/NX
    if not (dll_chars & _DLLCHAR_NX_COMPAT):
        findings.append(
            finding(
                "STATIC-WIN-003",
                "DEP/NX etkin değil (NX_COMPAT yok)",
                "İkilide NX_COMPAT bayrağı eksik; veri yürütme engellemesi (DEP) devre dışı "
                "kalabilir ve yığın/öbek üzerindeki veriler kod gibi çalıştırılabilir. "
                "Bağlayıcıda /NXCOMPAT seçeneğini etkinleştirin.",
                StaticLocation(
                    file=rel_path,
                    element="DllCharacteristics.NX_COMPAT",
                    excerpt=f"DllCharacteristics=0x{dll_chars:04x}",
                ),
                cwe="CWE-693",
            )
        )

    if il_only:
        return

    load_cfg = getattr(pe, "DIRECTORY_ENTRY_LOAD_CONFIG", None)
    cfg_struct = getattr(load_cfg, "struct", None) if load_cfg is not None else None

    # STATIC-WIN-004: Control Flow Guard (IL-only .NET için uygulanmaz)
    if not (dll_chars & _DLLCHAR_GUARD_CF):
        findings.append(
            finding(
                "STATIC-WIN-004",
                "Control Flow Guard etkin değil (GUARD_CF yok)",
                "İkilide GUARD_CF bayrağı eksik; dolaylı çağrı hedefleri doğrulanmadığı için "
                "bellek bozulması sonrası kod yönlendirme saldırıları kolaylaşır. Derleyici ve "
                "bağlayıcıda /guard:cf seçeneğini etkinleştirin.",
                StaticLocation(
                    file=rel_path,
                    element="DllCharacteristics.GUARD_CF",
                    excerpt=f"DllCharacteristics=0x{dll_chars:04x}",
                ),
                cwe="CWE-693",
            )
        )
    else:
        guard_flags = int(getattr(cfg_struct, "GuardFlags", 0) or 0) if cfg_struct is not None else 0
        if (guard_flags & _IMAGE_GUARD_CF_INSTRUMENTED) == 0:
            findings.append(
                finding(
                    "STATIC-WIN-004",
                    "Control Flow Guard araçlanmamış (CF_INSTRUMENTED yok)",
                    "GUARD_CF bayrağı ayarlı ancak Load Config içindeki GuardFlags alanında "
                    "CF_INSTRUMENTED (0x100) biti yok; CFG kontrolleri etkinleştirilmemiş. Tüm "
                    "derleme birimlerinde /guard:cf kullanın.",
                    StaticLocation(
                        file=rel_path,
                        element="LoadConfig.GuardFlags",
                        excerpt=f"GuardFlags=0x{guard_flags:08x}",
                    ),
                    cwe="CWE-693",
                )
            )

    # STATIC-WIN-005: SafeSEH (yalnız 32 bit x86, IL-only değil)
    if machine == "x86" and not (dll_chars & _DLLCHAR_NO_SEH):
        seh_table = int(getattr(cfg_struct, "SEHandlerTable", 0) or 0) if cfg_struct is not None else 0
        seh_count = int(getattr(cfg_struct, "SEHandlerCount", 0) or 0) if cfg_struct is not None else 0
        if cfg_struct is None or seh_table == 0 or seh_count == 0:
            findings.append(
                finding(
                    "STATIC-WIN-005",
                    "SafeSEH etkin değil",
                    "32 bit x86 ikilide NO_SEH bayrağı yok ve Load Config içinde geçerli bir "
                    "SafeSEH işleyici tablosu bulunmuyor; yapısal istisna işleyici (SEH) üzerine "
                    "yazma saldırıları engellenemez. Bağlayıcıda /SAFESEH seçeneğini etkinleştirin.",
                    StaticLocation(
                        file=rel_path,
                        element="LoadConfig.SEHandlerTable",
                        excerpt=f"DllCharacteristics=0x{dll_chars:04x}; SEHandlerCount={seh_count}",
                    ),
                    cwe="CWE-693",
                )
            )

    # STATIC-WIN-009: Tehlikeli içe aktarmalar (IL-only değil)
    dangerous = _dangerous(_imported_names(pe))
    if dangerous:
        listing = ", ".join(dangerous)
        findings.append(
            finding(
                "STATIC-WIN-009",
                f"Tehlikeli içe aktarmalar ({len(dangerous)} işlev)",
                f"İkili sınır denetimi yapmayan eski C/Win32 işlevlerini içe aktarıyor: {listing}. "
                "Bu işlevler arabellek taşmasına (buffer overflow) yol açabilir; sınır denetimli "
                "karşılıklarıyla değiştirin.",
                StaticLocation(file=rel_path, element="imports", excerpt=listing[:300]),
                cwe="CWE-120",
            )
        )


def _check_signature_expiry(
    data: bytes,
    sec_dir: Any,
    rel_path: str,
    today: dt.date,
    findings: list[StaticFinding],
    skipped: list[str],
) -> None:
    blobs = _extract_pkcs7_blobs(data, sec_dir)
    if blobs is None:
        skipped.append(f"{rel_path}: Authenticode imza bloğu ayrıştırılamadı")
        return
    expired_found = False
    for blob in blobs:
        result = _signature_expired(blob, today)
        if result is None:
            skipped.append(f"{rel_path}: Authenticode PKCS#7 imzası ayrıştırılamadı")
        elif result:
            expired_found = True
    if expired_found:
        findings.append(
            finding(
                "STATIC-WIN-016",
                "Authenticode imzalama sertifikasının süresi geçmiş",
                "İkiliyi imzalayan sertifikanın geçerlilik süresi dolmuş ve imzada zaman "
                "damgası (countersignature / RFC 3161) bulunmuyor. İkiliyi güncel bir "
                "sertifikayla yeniden imzalayıp zaman damgası ekleyin.",
                StaticLocation(file=rel_path, element="Authenticode"),
                cwe="CWE-298",
            )
        )


def _data_directory(pe: Any, index: int) -> Any:
    dirs = getattr(pe.OPTIONAL_HEADER, "DATA_DIRECTORY", None)
    if dirs is None or index >= len(dirs):
        return None
    return dirs[index]


def _is_il_only(pe: Any, com_dir: Any) -> bool:
    if com_dir is None or int(com_dir.Size) < 20 or int(com_dir.VirtualAddress) == 0:
        return False
    try:
        raw = pe.get_data(int(com_dir.VirtualAddress), 20)
    except Exception:
        return False
    if not isinstance(raw, (bytes, bytearray)) or len(raw) < 20:
        return False
    flags = int(struct.unpack_from("<I", raw, 16)[0])
    return bool(flags & _COMIMAGE_FLAGS_ILONLY)


def _company_name(pe: Any) -> str | None:
    """VS_VERSIONINFO StringFileInfo içinden CompanyName değerini döndürür."""
    file_infos = getattr(pe, "FileInfo", None)
    if not file_infos:
        return None
    flat: list[Any] = []
    for item in file_infos:
        if isinstance(item, list):
            flat.extend(item)
        else:
            flat.append(item)
    for info in flat:
        for table in getattr(info, "StringTable", None) or ():
            entries = getattr(table, "entries", None)
            if not isinstance(entries, dict):
                continue
            for raw_key, raw_val in entries.items():
                key = (
                    raw_key.decode("utf-8", errors="replace") if isinstance(raw_key, bytes) else str(raw_key)
                )
                if key != "CompanyName":
                    continue
                val = (
                    raw_val.decode("utf-8", errors="replace") if isinstance(raw_val, bytes) else str(raw_val)
                )
                cleaned = val.strip("\x00").strip()
                if cleaned:
                    return cleaned
    return None


def _has_bundle(data: bytes) -> bool:
    """32 baytlık .NET tek dosya imzası ve hemen önündeki geçerli int64 ofseti kontrol eder."""
    start = 0
    total = len(data)
    while True:
        pos = data.find(_BUNDLE_SIGNATURE, start)
        if pos == -1:
            return False
        if pos >= 8:
            offset = int(struct.unpack_from("<q", data, pos - 8)[0])
            if 0 < offset < total:
                return True
        start = pos + 1


def _imported_names(pe: Any) -> list[str]:
    names: list[str] = []
    for entry in getattr(pe, "DIRECTORY_ENTRY_IMPORT", None) or ():
        for imp in getattr(entry, "imports", None) or ():
            raw = getattr(imp, "name", None)
            if not raw:
                continue
            if isinstance(raw, bytes):
                names.append(raw.decode("ascii", errors="replace"))
            else:
                names.append(str(raw))
    return names


def _dangerous(names: Iterable[str]) -> list[str]:
    """İçe aktarılan işlev adlarından tehlikeli olanları tekrarsız ve sıralı döndürür."""
    return sorted({name for name in names if name in DANGEROUS_IMPORTS})


def _requires_admin(text: str) -> bool:
    """Manifest metninde `requestedExecutionLevel` için `requireAdministrator` ister mi?"""
    cleaned = _XML_COMMENT_RE.sub("", text)
    return _REQUIRE_ADMIN_RE.search(cleaned) is not None


def _manifest_texts(pe: Any) -> list[str]:
    """PE kaynak ağacındaki RT_MANIFEST (24) girdilerini metin olarak okur."""
    res_dir = getattr(pe, "DIRECTORY_ENTRY_RESOURCE", None)
    if res_dir is None:
        return []
    texts: list[str] = []
    for type_entry in getattr(res_dir, "entries", None) or ():
        if getattr(type_entry, "id", None) != _RT_MANIFEST:
            continue
        type_sub = getattr(type_entry, "directory", None)
        for name_entry in getattr(type_sub, "entries", None) or ():
            name_sub = getattr(name_entry, "directory", None)
            for lang_entry in getattr(name_sub, "entries", None) or ():
                data_obj = getattr(lang_entry, "data", None)
                data_struct = getattr(data_obj, "struct", None)
                if data_struct is None:
                    continue
                size = int(getattr(data_struct, "Size", 0) or 0)
                rva = int(getattr(data_struct, "OffsetToData", 0) or 0)
                if size <= 0 or size > _MAX_MANIFEST_BYTES or rva <= 0:
                    continue
                try:
                    raw = pe.get_data(rva, size)
                except Exception:
                    continue
                if isinstance(raw, (bytes, bytearray)):
                    texts.append(_decode_manifest(bytes(raw)))
    return texts


def _decode_manifest(raw: bytes) -> str:
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16", errors="replace")
    return raw.decode("utf-8-sig", errors="replace")


def _extract_pkcs7_blobs(data: bytes, sec_dir: Any) -> list[bytes] | None:
    """SECURITY dizinindeki WIN_CERTIFICATE girdilerinden PKCS#7 (tür 2) bloklarını çıkarır."""
    offset = int(getattr(sec_dir, "VirtualAddress", 0) or 0)
    size = int(getattr(sec_dir, "Size", 0) or 0)
    if offset <= 0 or size < 8 or offset + size > len(data):
        return None
    end = offset + size
    pos = offset
    blobs: list[bytes] = []
    while pos + 8 <= end:
        dw_length, _revision, cert_type = struct.unpack_from("<IHH", data, pos)
        if dw_length < 8 or pos + dw_length > end:
            return None
        if cert_type == _WIN_CERT_TYPE_PKCS_SIGNED_DATA:
            blobs.append(data[pos + 8 : pos + dw_length])
        pos += (dw_length + 7) & ~7
    return blobs or None


def _match_signer_cert(certs: list[Any], signer_info: Any) -> Any:
    if signer_info is not None:
        sid = signer_info["sid"]
        if sid.name == "issuer_and_serial_number":
            iasn = sid.chosen
            issuer_der = iasn["issuer"].dump()
            issuer_native = iasn["issuer"].native
            serial = iasn["serial_number"].native
            for cert in certs:
                if cert.serial_number == serial and (
                    cert.issuer.dump() == issuer_der or cert.issuer.native == issuer_native
                ):
                    return cert
    return certs[0]


def _has_timestamp(signer_info: Any) -> bool:
    unsigned_attrs = signer_info["unsigned_attrs"]
    if not unsigned_attrs or isinstance(unsigned_attrs, core.Void):
        return False
    return any(attr["type"].dotted in _TIMESTAMP_OIDS for attr in unsigned_attrs)


def _signature_expired(blob: bytes, today: dt.date) -> bool | None:
    """PKCS#7 SignedData içindeki imzalayan sertifikanın süresini denetler.

    Süresi geçmiş ve zaman damgası yoksa `True`, geçerli ya da zaman damgalıysa `False`,
    ayrıştırma hatasında `None` döndürür. İmza doğrulaması yapılmaz (ADR 0045 §4).
    """
    try:
        info = cms.ContentInfo.load(blob)
        if info["content_type"].native != "signed_data":
            return None
        signed_data = info["content"]
        raw_certs = signed_data["certificates"]
        if not raw_certs or isinstance(raw_certs, core.Void):
            return None
        certs = [choice.chosen for choice in raw_certs if choice.name == "certificate"]
        if not certs:
            return None
        signer_infos = signed_data["signer_infos"]
        signer_info = signer_infos[0] if signer_infos and len(signer_infos) > 0 else None
        cert = _match_signer_cert(certs, signer_info)
        not_after = cert.not_valid_after
        if not_after is None:
            return None
        if bool(not_after.date() >= today):
            return False
        return signer_info is None or not _has_timestamp(signer_info)
    except Exception:
        return None
