from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from aegis.core.errors import ConfigError, ScopeViolation
from aegis.core.scope import HostPattern, ScopeConfig, ScopeGuard, load_scope

AUTH = {"statement": "Sahibiyim.", "owner": "Test Kişi", "date": "2026-12-08"}


def guard(
    allowed: list[str], denied: list[str] | None = None, auth: dict[str, Any] | None = None
) -> ScopeGuard:
    return ScopeGuard(
        ScopeConfig.model_validate(
            {
                "authorization": AUTH if auth is None else auth,
                "network": {"allowed_hosts": allowed, "denied_hosts": denied or []},
            }
        )
    )


@pytest.mark.parametrize(
    "url",
    [
        "https://api.example.com/notes/1",
        "https://API.Example.COM./x",
        "http://127.0.0.1:8000/health",
        "http://10.0.2.2:8000/",
        "https://deep.sub.staging.example.org/",
        "http://[::1]:9000/",
        "http://192.168.10.20/",
    ],
)
def test_allowed(url: str) -> None:
    g = guard(
        [
            "api.example.com",
            "127.0.0.1:8000",
            "10.0.2.2:8000",
            "*.staging.example.org",
            "[::1]:9000",
            "192.168.0.0/16",
        ]
    )
    g.check(url)
    assert g.is_allowed(url)


@pytest.mark.parametrize(
    ("url", "reason"),
    [
        ("https://evil.com/", "kapsam dışında"),
        ("https://api.example.com.evil.com/", "kapsam dışında"),
        ("https://staging.example.org/", "kapsam dışında"),  # joker kökü kapsamaz
        ("https://xstaging.example.org/", "kapsam dışında"),
        ("http://127.0.0.1:8001/", "kapsam dışında"),  # port farklı
        ("ftp://api.example.com/", "http/https"),
        ("https:///nohost", "host yok"),
        ("http://api.example.com:notaport/", "geçersiz port"),
    ],
)
def test_denied(url: str, reason: str) -> None:
    g = guard(["api.example.com", "127.0.0.1:8000", "*.staging.example.org"])
    with pytest.raises(ScopeViolation, match=reason):
        g.check(url)
    assert not g.is_allowed(url)


def test_denied_takes_precedence() -> None:
    g = guard(["*.example.com", "10.0.0.0/8"], denied=["admin.example.com", "10.0.0.5"])
    g.check("https://api.example.com/")
    with pytest.raises(ScopeViolation, match="yasak"):
        g.check("https://admin.example.com/")
    with pytest.raises(ScopeViolation, match="yasak"):
        g.check("http://10.0.0.5/")
    g.check("http://10.0.0.6/")


@pytest.mark.parametrize(
    "auth",
    [
        {},
        {"statement": "", "owner": "x", "date": "2026-12-08"},
        {"statement": "x", "owner": " ", "date": "2026-12-08"},
        {"statement": "x", "owner": "y"},
    ],
)
def test_empty_authorization_blocks_everything(auth: dict[str, Any]) -> None:
    g = guard(["api.example.com"], auth=auth)
    with pytest.raises(ScopeViolation, match="yetki beyanı"):
        g.check("https://api.example.com/")


@pytest.mark.parametrize(
    "pattern",
    [
        "",
        "https://x.com",
        "a*.example.com",
        "*.ex*ample.com",
        "x.com:0",
        "x.com:99999",
        "[::1",
        "10.0.0.0/33",
        "[::1]:abc",
    ],
)
def test_invalid_patterns(pattern: str) -> None:
    with pytest.raises(ValueError, match=r"geçersiz|joker"):
        HostPattern.parse(pattern)


def test_pattern_with_ipv6_without_port() -> None:
    assert HostPattern.parse("[::1]").matches("::1", 443)
    assert not HostPattern.parse("10.0.0.0/8").matches("example.com", 80)


def test_load_scope(tmp_path: Path) -> None:
    repo_example = Path(__file__).resolve().parents[3] / "config" / "scope.example.yaml"
    example = load_scope(repo_example)
    assert not example.authorization.is_complete  # örnek bilinçli olarak boş
    assert example.network.denied_hosts

    good = tmp_path / "scope.yaml"
    good.write_text(
        "authorization: {statement: s, owner: o, date: 2026-12-08}\n"
        "network: {allowed_hosts: ['127.0.0.1:8000']}\n",
        encoding="utf-8",
    )
    ScopeGuard(load_scope(good)).check("http://127.0.0.1:8000/x")

    with pytest.raises(ConfigError, match="bulunamadı"):
        load_scope(tmp_path / "yok.yaml")
    bad = tmp_path / "bad.yaml"
    bad.write_text("network: {allowed_hosts: ['https://x.com']}\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="allowed_hosts"):
        load_scope(bad)
    broken = tmp_path / "broken.yaml"
    broken.write_text("network: [\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="YAML"):
        load_scope(broken)


def test_scheme_does_not_change_port_match() -> None:
    g = guard(["127.0.0.1:8000", "api.example.com:443"])
    g.check("https://127.0.0.1:8000/")  # açık port eşleşir; şema kapsam kararı vermez
    g.check("https://api.example.com/")  # https varsayılan portu 443
    with pytest.raises(ScopeViolation):
        g.check("http://api.example.com/")  # http varsayılan portu 80


def test_wildcard_with_trailing_dot() -> None:
    assert HostPattern.parse("*.example.com.").matches("api.example.com", 443)
