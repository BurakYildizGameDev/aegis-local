"""Sır tarayıcı (desenler, entropi, placeholder, test dizinleri, kütüphane tekrarı, maskeleme) ve güvenli
ZIP denetimi (üye sayısı, sıkıştırma bombası, yol geçişi)."""

from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

from aegis.static.base import UnsafeArchive, check_archive
from aegis.static.secrets import SecretScanner, SecretSource, load_patterns, mask, shannon_entropy


@pytest.fixture(scope="module")
def scanner() -> SecretScanner:
    return SecretScanner(load_patterns())


def ids(scanner: SecretScanner, *texts: str, file: str = "res/values/strings.xml") -> list[str]:
    sources = [SecretSource(file, f"string s{i}", t) for i, t in enumerate(texts)]
    return [f.candidate.rule_id for f in scanner.scan(sources)]


def test_patterns(scanner: SecretScanner) -> None:
    assert ids(scanner, "aws_access_key_id = AKIA4AEGISX7Q2LMN8RT") == ["STATIC-SECRET-AWS"]
    assert ids(scanner, "key=AIzaSyD3xQ9rT2vW8mN4pL6kJ1hG5fE7cB0aZyX") == ["STATIC-SECRET-GOOGLE-API"]
    body = (
        "MIIEowIBAAKCAQEAu1SU1LfVLPHCozMxH2Mo4lgOEePzNm0tRgeLezV6ffAt0gunVTLw7onLRnrq0/IzW7yWR7QkrmBL7jTKEn5u"
    )
    assert ids(scanner, f"-----BEGIN RSA PRIVATE KEY-----\n{body}") == ["STATIC-SECRET-PRIVATE-KEY"]
    # A17 (KeePassDX): PEM ayrıştıran kodda yalnızca başlık sabiti var, anahtar yok.
    assert ids(scanner, "-----BEGIN PRIVATE KEY-----") == []
    assert ids(scanner, "https://notes-prod-7f3a.firebaseio.com") == ["STATIC-SECRET-FIREBASE-URL"]
    assert ids(scanner, "xoxb-81726354902-QwErTyUiOpAs") == ["STATIC-SECRET-SLACK"]
    assert ids(scanner, "client_secret = q8Zr2Lm7Xp4Kd9Tv1Wb6Ny3Hs5Jf0Gc") == ["STATIC-SECRET-GENERIC"]


def test_false_positive_reduction(scanner: SecretScanner) -> None:
    assert ids(scanner, "AKIAIOSFODNN7EXAMPLE") == []  # AWS belgelerindeki örnek değer
    assert ids(scanner, "api_key = YOUR_API_KEY_HERE_PLEASE") == []
    assert ids(scanner, "client_secret = aaaaaaaaaaaaaaaaaaaaaaaa") == []  # düşük entropi
    assert ids(scanner, "AKIA4AEGISX7Q2LMN8RT", file="assets/test/fixtures.json") == []
    many = ["AKIA4AEGISX7Q2LMN8RT"] * 20
    assert ids(scanner, *many) == []  # aynı değer 20 yerde → kütüphane sabiti
    assert scanner.skipped["library_repeat"] == 1


def test_same_secret_in_many_places_is_one_finding(scanner: SecretScanner) -> None:
    sources = [
        SecretSource("res/values/strings.xml", "string a", "AKIA4AEGISX7Q2LMN8RT"),
        SecretSource("assets/config.json", "", '{"k": "AKIA4AEGISX7Q2LMN8RT"}'),
    ]
    [found] = scanner.scan(sources)
    assert "AKIA4AEGISX7Q2LMN8RT" not in found.candidate.description  # değerin tamamı yazılmaz
    assert "AKIA…8RT" not in found.candidate.description
    assert "AKIA…N8RT (20 karakter" in found.candidate.description
    assert "2 yerde" in found.candidate.description


def test_mask_and_entropy() -> None:
    assert mask("short").startswith("…")
    assert mask("AKIA4AEGISX7Q2LMN8RT").startswith("AKIA…N8RT (20 karakter, sha256:")
    assert shannon_entropy("") == 0
    assert shannon_entropy("aaaa") == 0
    assert shannon_entropy("abcd") == pytest.approx(2.0)


def test_pattern_file_errors(tmp_path: Path) -> None:
    from aegis.core.errors import ConfigError

    bad = tmp_path / "p.yaml"
    bad.write_text(
        "schema_version: 1\npatterns: [{id: X, title: t, regex: '(', group: 0}]\n", encoding="utf-8"
    )
    with pytest.raises(ConfigError, match="geçersiz regex"):
        load_patterns(bad)
    bad.write_text(
        "schema_version: 1\npatterns: [{id: X, title: t, regex: 'a', group: 2}]\n", encoding="utf-8"
    )
    with pytest.raises(ConfigError, match="grup"):
        load_patterns(bad)


def _zip(path: Path, members: dict[str, bytes]) -> Path:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in members.items():
            z.writestr(name, data)
    return path


def test_archive_ok(tmp_path: Path) -> None:
    assert check_archive(_zip(tmp_path / "a.apk", {"AndroidManifest.xml": b"x" * 10})) == 10


@pytest.mark.parametrize("name", ["../evil.so", "/abs/path", "assets/../../x", "C:/win.dll", "a\\..\\..\\b"])
def test_archive_zip_slip(tmp_path: Path, name: str) -> None:
    with pytest.raises(UnsafeArchive, match="yol geçişi"):
        check_archive(_zip(tmp_path / "a.apk", {"ok.txt": b"1", name: b"2"}))


def test_archive_bomb_and_members(tmp_path: Path) -> None:
    bomb = _zip(tmp_path / "b.apk", {"a.bin": b"\0" * 2_000_000})  # birkaç KB'a sıkışır
    assert bomb.stat().st_size < 50_000
    with pytest.raises(UnsafeArchive, match="açılmış boyut"):
        check_archive(bomb, max_total=1_000_000)
    many = _zip(tmp_path / "m.apk", {f"f{i}": b"" for i in range(30)})
    with pytest.raises(UnsafeArchive, match="üye"):
        check_archive(many, max_members=20)
    (tmp_path / "x.apk").write_bytes(b"not a zip")
    with pytest.raises(UnsafeArchive, match="okunamadı"):
        check_archive(tmp_path / "x.apk")
