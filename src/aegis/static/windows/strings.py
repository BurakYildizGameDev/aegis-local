"""İkililerden ASCII ve UTF-16LE dizge ve URL çıkarma — ADR 0045 §5.

Tek geçişli bayt düzenli ifadesiyle çalışır (Python bayt döngüsü kullanmaz); en çok `max_bytes` okur,
ilk görünme sırasını korur, yinelemeleri eler ve `max_strings` sınırında durur.
"""

from __future__ import annotations

import functools
import re
from collections.abc import Iterable

from aegis.static.windows.model import MAX_STRING_SCAN_BYTES, MAX_STRINGS, MIN_STRING_LEN

# URL şeması sonrası boşluk, tırnak ve açısal parantezlerde durur; şema sonrası en az bir karakter ister.
_URL_RE = re.compile(r"https?://[^\s\"'<>/][^\s\"'<>]*")
_SCHEME_RE = re.compile(r"(?<![A-Za-z0-9+.-])([A-Za-z][A-Za-z0-9+.-]{2,31})://")
_FLAG_RE = re.compile(r"^(?:--[A-Za-z][A-Za-z_-]{1,30}|-[A-Za-z][A-Za-z_-]{0,30}|/(?:[A-Za-z]{1,16}|\?))$")
_ICU_NOISE = frozenset(
    {
        "polyton",
        "arevmda",
        "arevela",
        "provenc",
        "fonipa",
        "fonupa",
        "navajo",
        "pinyin",
        "scotland",
        "valencia",
        "wadegile",
        "rozaj",
        "saaho",
        "heploc",
        "tarask",
        "monoton",
    }
)
# (W9) .NET barındırıcısının (apphost/hostfxr) kendi seçenekleri; uygulamanın değil. Üçüncü turda `--depsfile`
# değersiz verilince barındırıcı başlatmayı reddetti ve "süreç öldü" sayıldı.
_DOTNET_HOST_FLAGS = frozenset(
    {
        "--depsfile",
        "--additionalprobingpath",
        "--additional-deps",
        "--fx-version",
        "--runtimeconfig",
        "--roll-forward",
        "--roll-forward-on-no-candidate-fx",
        "--list-runtimes",
        "--list-sdks",
        "--info",
    }
)
_SLASH_FLAGS = frozenset(
    {
        "?",
        "h",
        "help",
        "version",
        "s",
        "q",
        "quiet",
        "silent",
        "install",
        "uninstall",
        "log",
        "debug",
        "verbose",
        "portable",
        "minimized",
        "nosplash",
        "reset",
        "safe",
        "register",
        "unregister",
    }
)
_KNOWN_SCHEMES = frozenset(
    {
        "http",
        "https",
        "ftp",
        "ftps",
        "sftp",
        "file",
        "ws",
        "wss",
        "mailto",
        "data",
        "about",
        "javascript",
        "vbscript",
        "res",
        "jar",
        "ldap",
        "ldaps",
        "net.tcp",
        "net.pipe",
        "net.msmq",
        "msmq.formatname",
        "urn",
        "tcp",
        "udp",
        "ssh",
        "git",
        "svn",
        "smb",
        "nfs",
        "rtsp",
        "rtmp",
        "sip",
        "tel",
        "chrome",
        "chrome-extension",
        "edge",
        "devtools",
        "blob",
        "filesystem",
        "view-source",
        "ms-appx",
        "ms-appx-web",
        "ms-appdata",
        "ms-settings",
        "ms-windows-store",
        "ms-resource",
        "pack",
        "clsid",
        "x-schema",
        "xmlns",
        "shell",
        "mk",
        "its",
        "mhtml",
        "avares",
        "resm",
        "qrc",
        "app",
        "asset",
        "flutter-asset",
        "chrome-untrusted",
        "jrt",
        "jimage",
    }
)


def find_schemes(strings: Iterable[str]) -> list[str]:
    """Dizgelerden standart dışı URI şemalarını sırayla ve tekrarsız çıkarır."""
    out: list[str] = []
    seen: set[str] = set()
    for text in strings:
        for match in _SCHEME_RE.finditer(text):
            scheme = match.group(1).lower()
            if scheme.isdigit() or any(c.isdigit() for c in scheme):
                continue
            if scheme.endswith(("http", "https", "ws", "wss", "ftp")) and scheme not in {
                "http",
                "https",
                "ws",
                "wss",
                "ftp",
            }:
                continue
            if "." in scheme and not re.fullmatch(r"[a-z]+(?:\.[a-z0-9-]+){2,}", scheme):
                continue
            if scheme not in _KNOWN_SCHEMES and not scheme.startswith("ms-") and scheme not in seen:
                seen.add(scheme)
                out.append(scheme)
    return out


def find_cli_flags(strings: Iterable[str], limit: int = 200) -> list[str]:
    """Tam dizgesi komut satırı bayrağına benzeyenleri sırayla ve tekrarsız çıkarır."""
    out: list[str] = []
    seen: set[str] = set()
    for text in strings:
        match = _FLAG_RE.fullmatch(text)
        body = text.lstrip("-") if text.startswith("-") else text[1:]
        camel = re.fullmatch(r"[a-z]+(?:[A-Z][a-z]+)+", body) is not None
        valid_dash = bool(re.fullmatch(r"[a-z][a-z_]*(?:-[a-z_]+)*", body)) or camel
        slash_valid = (
            body == "?" or bool(re.fullmatch(r"[a-z]+", body)) or bool(re.fullmatch(r"[A-Z][a-z]+", body))
        )
        if (
            match
            and (
                (text.startswith("/") and slash_valid and body.casefold() in _SLASH_FLAGS)
                or (
                    text.startswith("-")
                    and valid_dash
                    and not any(char.isdigit() for char in body)
                    and not re.search(r"([A-Za-z])\1\1", body)
                    and body.casefold() not in _ICU_NOISE
                    and text.casefold() not in _DOTNET_HOST_FLAGS
                )
            )
            and text.casefold() not in seen
        ):
            seen.add(text.casefold())
            out.append(text)
            if len(out) >= limit:
                break
    return out


@functools.lru_cache(maxsize=16)
def _string_pattern(min_len: int) -> re.Pattern[bytes]:
    """ASCII (0x20-0x7E, TAB) ve UTF-16LE (0x20-0x7E, 0xA0-0x17F) dizileri için tek geçişli desen."""
    n = str(min_len).encode("ascii")
    # UTF-16LE önce denenir: kısa `min_len` değerlerinde `A\x00B\x00` iki baytlık birim olarak yakalanır;
    # ASCII bitimindeki `\x00` ise sonraki UTF-16LE dizgesine karışmaz.
    return re.compile(
        rb"(?P<u16>(?:[\x20-\x7e\xa0-\xff]\x00|[\x00-\x7f]\x01){" + n + rb",})|[\x09\x20-\x7e]{" + n + rb",}"
    )


def extract_strings(
    data: bytes,
    *,
    min_len: int = MIN_STRING_LEN,
    max_bytes: int = MAX_STRING_SCAN_BYTES,
    max_strings: int = MAX_STRINGS,
) -> list[str]:
    """Bayt tamponunun ilk `max_bytes` kısmından ASCII ve UTF-16LE dizgeleri çıkarır."""
    if not data or min_len <= 0 or max_bytes <= 0 or max_strings <= 0:
        return []
    buf = data[:max_bytes]
    pattern = _string_pattern(min_len)
    seen: set[str] = set()
    out: list[str] = []
    for match in pattern.finditer(buf):
        raw = match.group()
        text = raw.decode("utf-16le") if match.lastindex is not None else raw.decode("ascii")
        if text not in seen:
            seen.add(text)
            out.append(text)
            if len(out) >= max_strings:
                break
    return out


def find_urls(strings: Iterable[str]) -> list[str]:
    """Dizge koleksiyonundan `http://` ve `https://` URL'lerini sırayla ve tekrarsız çıkarır."""
    seen: set[str] = set()
    out: list[str] = []
    for text in strings:
        if "://" not in text:
            continue
        for match in _URL_RE.finditer(text):
            url = match.group()
            if url not in seen:
                seen.add(url)
                out.append(url)
    return out
