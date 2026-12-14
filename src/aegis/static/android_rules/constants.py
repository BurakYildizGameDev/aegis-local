"""Fuzz sözlüğü: uygulamanın kendi kodundaki sabitler — ADR 0034.

Belirli bir girdiyle tetiklenen hata rastgele girdiyle bulunmaz; aranan değer ise çoğu zaman uygulama
paketinin içinde düz metin durur. İki kaynak okunur:

- **DEX** (`depth: full`): `String.equals` ve benzerlerine verilen sabitler (karşılaştırıldıkları kesindir),
- **native kütüphaneler** (her derinlikte): ELF `.rodata` bölümündeki metinler. Karşılaştırılıp
  karşılaştırılmadıkları bilinmez; tek sözcükler öne alınır.

ELF başlığı güvenilmeyen girdidir: bozuk dosyada sonuç boştur, istisna çıkmaz.
"""

from __future__ import annotations

import re
import struct
from collections.abc import Callable, Iterable

from aegis.core.hints import InputConstant
from aegis.static.android_rules.code import MethodIR, calls, const_before

MAX_LENGTH = 64
MAX_LIBRARY_BYTES = 32 * 1024 * 1024
# Bundan çok metni olan kütüphane genel amaçlı bir motordur (oyun, tarayıcı, veritabanı): sözlüğü gürültüye
# boğar.
MAX_LIBRARY_STRINGS = 300
MAX_CONSTANTS = 200
_LIBRARIES = re.compile(
    r"lib(?:androidx\.|c\+\+_shared|flutter|unity|il2cpp|mono|main\.so|react|hermes|jsc|fb|folly|glog"
    r"|crashlytics|sqlite|sqlcipher|realm|ssl|crypto|curl|cronet|webp|jpeg|png|avif|gif|imagepipeline"
    r"|ffmpeg|av(?:codec|format|util)|opencv|tensorflow|tflite|datastore|sentry|bugsnag|conscrypt)"
)
_ABIS = ("arm64-v8a", "x86_64", "armeabi-v7a", "x86")  # aynı kod, tek mimari yeter
_TEXT = re.compile(rb"[\x20-\x7e]{3,}(?=\x00)")
_WORD = re.compile(r"[\w@.+\-#*!]+")
# JNI imzası ve sınıf yolu, printf kalıbı, derleyici izi: kullanıcı girdisi olamaz.
_NOISE = re.compile(
    r"^!?\(.*\)\[?[VZBCSIJFDL]|^\w+(?:/[\w$]+)+;?$|%[-0-9.]*l?[a-z]|^Java_|^_Z|^\.|^GLIBC|^clang", re.ASCII
)
_COMPARE = (
    "Ljava/lang/String;->equals(",
    "Ljava/lang/String;->equalsIgnoreCase(",
    "Ljava/lang/String;->contentEquals(",
    "Landroid/text/TextUtils;->equals(",
    "Lkotlin/jvm/internal/Intrinsics;->areEqual(Ljava/lang/Object;",
    "Lkotlin/text/StringsKt__StringsJVMKt;->equals(",
    "Lkotlin/text/StringsKt;->equals",
)


def usable(value: str) -> bool:
    return len(value.strip()) >= 2 and len(value) <= MAX_LENGTH and value.isprintable()


def compared(methods: Iterable[MethodIR]) -> list[InputConstant]:
    """Metin karşılaştırmasına sabit olarak verilen değerler."""
    found: dict[str, InputConstant] = {}
    for m in methods:
        for target in _COMPARE:
            for index, ins in calls(m, target):
                for reg in ins.regs[:2]:
                    value = const_before(m, index, reg)
                    if isinstance(value, str) and usable(value):
                        found.setdefault(value, InputConstant(value=value, source="dex", where=m.where))
    return sorted(found.values(), key=lambda c: c.value)


def native(files: Iterable[str], read: Callable[[str], bytes]) -> list[InputConstant]:
    """Uygulamanın kendi `.so` dosyalarındaki metinler; tek sözcükler önce."""
    chosen: dict[str, str] = {}
    for abi in reversed(_ABIS):
        for name in files:
            parts = name.split("/")
            if len(parts) == 3 and parts[:2] == ["lib", abi] and parts[2].endswith(".so"):
                chosen[parts[2]] = name  # listede önde olan mimari son yazılır
    found: dict[str, InputConstant] = {}
    for library, path in sorted(chosen.items()):
        if _LIBRARIES.match(library):
            continue
        texts = [t for t in rodata_strings(read(path)) if usable(t) and not _NOISE.search(t)]
        stem = library.removeprefix("lib").removesuffix(".so")
        if len(texts) > MAX_LIBRARY_STRINGS:
            continue
        for text in texts:
            if text != stem:  # log etiketi
                found.setdefault(text, InputConstant(value=text, source="native", where=path))
    return sorted(found.values(), key=lambda c: (_WORD.fullmatch(c.value) is None, len(c.value), c.value))


def rodata_strings(data: bytes) -> list[str]:
    if len(data) > MAX_LIBRARY_BYTES or data[:4] != b"\x7fELF" or len(data) < 64 or data[5] != 1:
        return []
    wide = data[4] == 2
    try:
        table = struct.unpack_from("<Q", data, 0x28)[0] if wide else struct.unpack_from("<I", data, 0x20)[0]
        size, count, names_index = struct.unpack_from("<HHH", data, 0x3A if wide else 0x2E)
        layout = "<IIQQQQ" if wide else "<IIIIII"
        sections = [struct.unpack_from(layout, data, table + i * size) for i in range(count)]
        names = sections[names_index][4]
        for name, _, _, _, offset, length in sections:
            if data[names + name : names + name + 8] == b".rodata\x00":
                block = data[offset : offset + length]
                return list(dict.fromkeys(m.decode("ascii") for m in _TEXT.findall(block)))
    except (struct.error, IndexError, OverflowError):  # başlıktaki adresler dosyanın dışını gösteriyor
        pass
    return []
