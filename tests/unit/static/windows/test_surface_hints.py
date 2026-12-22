"""W8 (ADR 0046) statik ipuçları: dizgelerden standart dışı şemalar ve komut satırı bayrakları."""

from __future__ import annotations

import datetime as dt
import shutil
from pathlib import Path

from aegis.core.config import StaticSection
from aegis.static.base import StaticContext
from aegis.static.windows.analyzer import WindowsStaticAnalyzer
from aegis.static.windows.strings import find_cli_flags, find_schemes

PE = Path(__file__).resolve().parents[4] / "tests" / "fixtures" / "windows" / "pe"


def test_find_schemes_drops_well_known_and_ms_prefixed() -> None:
    texts = [
        "https://x.test/a",
        "AegisNotes://open/1",
        "ms-settings://display",
        "ms-gamingoverlay://x",
        "file://c/x",
        "mailto://a",
        "net.tcp://h",
        "myapp://a and aegisnotes://b",
    ]
    assert find_schemes(texts) == ["aegisnotes", "myapp"]


def test_find_schemes_needs_boundary_and_length() -> None:
    assert find_schemes(["xx://a"]) == []  # en az 3 karakter
    assert find_schemes(["a1b2c://x"]) == []
    assert find_schemes(["foo.bar+baz://x"]) == []


def test_find_cli_flags_whole_string_only_and_dedup_case_insensitive() -> None:
    texts = [
        "--logout",
        "--LOGOUT",
        "-v",
        "/safe",
        "--crash title",
        "C:/x/y",
        "-",
        "--",
        "-1",
        "/a/b",
        "--x",
        "--xy",
    ]
    assert find_cli_flags(texts) == [
        "--logout",
        "-v",
        "/safe",
        "--xy",
    ]  # "--x": çift tireden sonra en az iki harf


def test_find_cli_flags_limit_keeps_first_seen_order() -> None:
    texts = ["--flag", "--verbose", "--settings", "--help"]
    assert find_cli_flags(texts, limit=3) == ["--flag", "--verbose", "--settings"]


def test_analyzer_reports_flags_and_code_schemes_from_own_binaries(tmp_path: Path) -> None:
    app_dir = tmp_path / "uygulama"
    app_dir.mkdir()
    shutil.copy(PE / "dotnet" / "AegisTargetWin.exe", app_dir / "AegisTargetWin.exe")
    shutil.copy(PE / "dotnet" / "AegisTargetWin-buggy.dll", app_dir / "AegisTargetWin.dll")
    shutil.copy(PE / "dotnet" / "System.Numerics.dll", app_dir / "System.Numerics.dll")

    result = WindowsStaticAnalyzer(today=dt.date(2026, 12, 20)).analyze(
        app_dir, StaticContext(StaticSection())
    )

    assert "aegisnotes://*" in result.hints.deep_link_patterns
    assert {"--self-check", "--logout", "--register", "--unregister", "--crash"} <= set(
        result.hints.cli_flags
    )
    assert len(result.hints.cli_flags) == len({f.casefold() for f in result.hints.cli_flags})
