"""Gizli değer tarayıcısı: kalıp seçenekleri."""

from __future__ import annotations

from aegis.static.secrets import SecretScanner, SecretSource, load_patterns


def test_generic_secret_in_code_must_be_a_string_literal() -> None:
    """(W9) Küçültülmüş JS'de `accessToken=Cd.Ex…` bir ifadedir; yalnız dizge sabiti gizli değer sayılır."""
    scanner = SecretScanner(load_patterns())
    expr = "var a=1;accessToken=Cd.EventEmitterFactory.createDefault.void0Zq9x;"
    literal = 'const cfg={access_token:"Zx8Qw2Lm9Rt4Yu7Io1Pa3Sd6Fg0Hj5Kl"};'
    found = scanner.scan(
        [
            SecretSource("resources/app.asar!/main.bundle.js", "script", expr),
            SecretSource("resources/app.asar!/main.bundle.js", "script", literal),
        ]
    )
    assert [f.candidate.rule_id for f in found] == ["STATIC-SECRET-GENERIC"]
    assert scanner.skipped["code_expression"] == 1
    # Yapılandırma dosyasında tırnaksız değer yine bulunur.
    conf = scanner.scan([SecretSource("app.ini", "text", "access_token=Zx8Qw2Lm9Rt4Yu7Io1Pa3Sd6Fg0Hj5Kl")])
    assert [f.candidate.rule_id for f in conf] == ["STATIC-SECRET-GENERIC"]
