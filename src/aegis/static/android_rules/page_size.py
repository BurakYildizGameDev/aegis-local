"""16 KB bellek sayfası — `STATIC-AND-NATIVE-002`.

Google Play, Android 15 (API 35) ve üstünü hedefleyen uygulamalardan 64 bit cihazlarda 16 KB sayfa desteği
ister. İki koşul okunur: ELF `PT_LOAD` bölümlerinin hizası (`p_align`) ve APK içinde sıkıştırılmadan duran
kütüphanenin dosya konumu. Yalnız 64 bit kütüphanelere bakılır; Java/Kotlin kodu etkilenmez.
"""

from __future__ import annotations

import struct
import zipfile
from collections.abc import Iterable
from pathlib import Path

from aegis.core.findings import FindingCategory
from aegis.core.hints import StaticFinding, StaticLocation
from aegis.static.base import finding

PAGE = 16 * 1024
ABIS = frozenset({"arm64-v8a", "x86_64"})
HEAD_BYTES = 64 * 1024  # ELF başlığı ve program başlıkları dosyanın başındadır
MAX_LIBRARIES = 1000
LISTED = 12
_PT_LOAD = 1


def load_alignment(head: bytes) -> int | None:
    """64 bit, küçük uçlu ELF'in `PT_LOAD` bölümlerinin en küçük hizası; okunamazsa None."""
    if len(head) < 64 or head[:6] != b"\x7fELF\x02\x01":
        return None
    (offset,) = struct.unpack_from("<Q", head, 32)
    size, count = struct.unpack_from("<HH", head, 54)
    if size < 56 or offset + size * count > len(head):
        return None
    aligns = [
        struct.unpack_from("<Q", head, at + 48)[0]
        for at in range(offset, offset + size * count, size)
        if struct.unpack_from("<I", head, at)[0] == _PT_LOAD
    ]
    return min(aligns, default=None)


def _data_offset(archive: zipfile.ZipFile, info: zipfile.ZipInfo) -> int | None:
    """Dosya verisinin arşivdeki konumu (yerel başlığın ek alanı merkezdekinden farklı olabilir)."""
    raw = archive.fp
    if raw is None:
        return None
    raw.seek(info.header_offset)
    header = raw.read(30)
    if len(header) < 30 or header[:4] != b"PK\x03\x04":
        return None
    name, extra = struct.unpack_from("<HH", header, 26)
    return info.header_offset + 30 + int(name) + int(extra)


def _problems(apk: Path, zip_offsets: bool) -> dict[str, str]:
    out: dict[str, str] = {}
    with zipfile.ZipFile(apk) as archive:
        libraries = [
            info
            for info in archive.infolist()
            if (parts := info.filename.split("/"))[0] == "lib"
            and len(parts) == 3
            and parts[1] in ABIS
            and parts[2].endswith(".so")
        ]
        for info in libraries[:MAX_LIBRARIES]:
            with archive.open(info) as stream:
                align = load_alignment(stream.read(HEAD_BYTES))
            if align is not None and align < PAGE:
                out[info.filename] = f"{align // 1024} KB hizalı" if align >= 1024 else f"{align} bayt hizalı"
            elif align is not None and zip_offsets and info.compress_type == zipfile.ZIP_STORED:
                offset = _data_offset(archive, info)
                if offset is not None and offset % PAGE:
                    out[info.filename] = "APK içinde 16 KB sınırında değil"
    return out


def evaluate(
    apks: Iterable[Path], target_sdk: int | None, *, zip_offsets: bool = True
) -> StaticFinding | None:
    """`zip_offsets`: APK mağazaya gidecek paketin kendisi mi (`.aab`'den araç ürettiyse değil)?"""
    problems: dict[str, str] = {}
    for apk in apks:
        try:
            problems |= _problems(apk, zip_offsets)
        except (OSError, zipfile.BadZipFile, RuntimeError, NotImplementedError):
            continue  # bozuk ya da şifreli parça: öteki kurallar da onu okuyamaz
    if not problems:
        return None
    names = sorted(problems)
    listing = ", ".join(f"{name} ({problems[name]})" for name in names[:LISTED])
    if len(names) > LISTED:
        listing += f" ve {len(names) - LISTED} kütüphane daha"
    play = (
        "Google Play, Android 15 ve üstünü hedefleyen uygulamanın güncellemesini bu yüzden reddedebilir."
        if target_sdk is not None and target_sdk >= 35
        else "Uygulama Android 15 ve üstünü hedeflediğinde Google Play bu desteği zorunlu tutar."
    )
    return finding(
        "STATIC-AND-NATIVE-002",
        f"16 KB bellek sayfası desteklenmiyor: {len(names)} native kütüphane",
        "16 KB bellek sayfası kullanan 64 bit cihazlarda bu kütüphaneler yüklenemeyebilir ve uygulama "
        f"açılmayabilir. {play} Kütüphaneyi NDK r28 ya da yenisiyle derleyin, hazır geliyorsa güncel "
        f"sürümünü kullanın; APK'yı `zipalign -P 16` ile hizalayın. Etkilenenler: {listing}",
        StaticLocation(file="lib/", element="page-size", excerpt=listing[:300]),
        category=FindingCategory.STABILITY,
        key="page-size",
    )
