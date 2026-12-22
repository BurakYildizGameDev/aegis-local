"""Windows ikili dizge ve URL çıkarma birim testleri — ADR 0045 §5."""

from __future__ import annotations

import pytest

from aegis.static.windows.strings import extract_strings, find_cli_flags, find_schemes, find_urls


@pytest.mark.parametrize(
    "flag",
    [
        "-optionsL3B",
        "-z2i4H",
        "/IDATx",
        "-IDAT8",
        "/u1D9U",
        "/QQQQQQQQQQQQQQ",
        "-J4444444444J",
        "-INFINITL9",
        "/tAD8o",
        "-XH33i",
        "-N27II72NN27II72N",
        "/FccFEedCHbbHFaa",
        "-H-H-H",
        "-S-d-s-",
        "-TTTTTL",
        "/e0e1e",
        "-nVCKKK",
        "/imageformats",
        "/platforms",
        "/icons",
        "/share",
        "/cache",
        "/tmp",
        "/config",
        "/texture",
        "/renderbuffer",
        "/StatusNotifierItem",
        "/inputmethod",
        "/ISO9796-2",
        "/PKCS1Padding",
        "/CBC",
        "/GCM",
        "-polyton",
        "-arevmda",
        "-provenc",
        "-fonipa",
        "-navajo",
    ],
)
def test_cli_noise_is_rejected(flag: str) -> None:
    assert find_cli_flags([flag]) == []


@pytest.mark.parametrize(
    "flag",
    [
        "--help",
        "--version",
        "-multiInst",
        "-quickPrint",
        "-nosession",
        "-noPlugin",
        "-alwaysOnTop",
        "-systemtray",
        "--no-enable-isolate-groups",
        "--profiler",
        "-classpath",
        "--module-path",
        "-version",
        "--dry-run",
        "-settings",
        "-verbose",
        "-clean",
        "--add-modules",
        "-n",
        "-y",
        "-c",
    ],
)
def test_real_cli_flags_are_kept(flag: str) -> None:
    assert find_cli_flags([flag]) == [flag]


@pytest.mark.parametrize(
    "scheme",
    [
        "bhttp",
        "chttp",
        "dhttps",
        "ehttp",
        "ihttp",
        "lhttp",
        "nhttp",
        "phttp",
        "italicmontserrathttps",
        "openfontlicense.orghttp",
        "repositoryurl+https",
        "repositoryurl3https",
        "repositoryurl8https",
        "hls+http",
    ],
)
def test_suffixed_scheme_noise_is_rejected(scheme: str) -> None:
    assert find_schemes([f"{scheme}://host"]) == []


def test_ascii_and_utf16le_order_and_dedup() -> None:
    buf = (
        b"\x00\xff"
        + b"first_ascii\tval"
        + b"\x00\x00"
        + "second_utf16".encode("utf-16le")
        + b"\x00\x00"
        + b"first_ascii\tval"
        + b"\x00\x00"
        + "first_ascii".encode("utf-16le")
        + b"\x00\x00"
        + "second_utf16".encode("utf-16le")
        + b"\x00\x00"
        + b"third_ascii"
    )
    assert extract_strings(buf) == [
        "first_ascii\tval",
        "second_utf16",
        "first_ascii",
        "third_ascii",
    ]


def test_turkish_letters_in_utf16le() -> None:
    turkish_all = "ÇğİıÖöŞşÜü_değer"
    second = "ŞifreliÖğeÜret"
    buf = (
        b"\x00\x00"
        + turkish_all.encode("utf-16le")
        + b"\x00\x00"
        + "ab\u0410cd".encode("utf-16le")  # Kiril karakteri (0x0410) diziyi böler
        + b"\x00\x00"
        + second.encode("utf-16le")
        + b"\x00\x00"
    )
    assert extract_strings(buf) == [turkish_all, second]


def test_min_len_and_empty_inputs() -> None:
    buf = b"short\x00sixchr\x00" + "beşli".encode("utf-16le") + b"\x00\x00" + "altılı".encode("utf-16le")
    assert extract_strings(buf) == ["sixchr", "altılı"]
    assert extract_strings(buf, min_len=5) == ["short", "sixchr", "beşli", "altılı"]
    assert extract_strings(b"") == []
    assert extract_strings(buf, min_len=0) == []
    assert extract_strings(buf, max_bytes=0) == []
    assert extract_strings(buf, max_strings=0) == []


def test_max_bytes_and_max_strings() -> None:
    first = b"alpha_one"
    second = b"beta_two"
    third = b"gamma_three"
    buf = first + b"\x00" + first + b"\x00" + second + b"\x00" + third

    # Yalnız ilk iki benzersiz dizgeyi al (aradaki yineleme kotayı tüketmez).
    assert extract_strings(buf, max_strings=2) == ["alpha_one", "beta_two"]

    # max_bytes sınırı üçüncü dizgeyi dışarıda bırakır.
    cutoff = len(first) + 1 + len(first) + 1 + len(second)
    assert extract_strings(buf, max_bytes=cutoff) == ["alpha_one", "beta_two"]


def test_find_urls_dedup_order_and_delimiters() -> None:
    strings = [
        'endpoint="https://api.example.com/v1/items?a=1&b=2" next',
        "see <http://internal.local:8080/health> and 'https://api.example.com/v1/items?a=1&b=2'",
        "ftp://ignored.example.com http:// not-a-url https://second.example.org/path\tmore",
    ]
    assert find_urls(strings) == [
        "https://api.example.com/v1/items?a=1&b=2",
        "http://internal.local:8080/health",
        "https://second.example.org/path",
    ]


def test_dotnet_host_flags_are_not_app_flags() -> None:
    assert find_cli_flags(["--depsfile", "--fx-version", "--runtimeconfig", "--verbose"]) == ["--verbose"]
