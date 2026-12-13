"""`aegis cert export` (A13.2, ADR 0014): CA'nın Android projesine konması."""

from __future__ import annotations

import ssl
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
from typer.testing import CliRunner

from aegis.cli.app import app
from aegis.core.errors import ConfigError
from aegis.drivers.android.cert import NSC_XML, export_android_res, pem_to_der
from aegis.network.proxy_manager import CA_CERT_NAME
from aegis.static.android_rules import nsc

DER = b"0\x03\x02\x01\x05"  # içerik önemli değil: biçim dönüşümü sınanır
PEM = ssl.DER_cert_to_PEM_cert(DER)
runner = CliRunner()


@pytest.fixture
def ca_dir(tmp_path: Path) -> Path:
    folder = tmp_path / "ca"
    folder.mkdir()
    (folder / CA_CERT_NAME).write_text(PEM, encoding="ascii")
    return folder


def test_res_directory_gets_certificate_and_config(tmp_path: Path) -> None:
    res = tmp_path / "app/src/debug/res"
    result = export_android_res(PEM, res)
    assert result.certificate == res / "raw/aegis_debug_ca.pem"
    assert pem_to_der(result.certificate.read_text(encoding="utf-8")) == DER
    assert result.nsc == res / "xml/network_security_config.xml"
    assert result.nsc.read_text(encoding="utf-8") == NSC_XML


def test_generated_config_trusts_ca_only_in_debug() -> None:
    import datetime as dt

    findings, summary = nsc.evaluate(ET.fromstring(NSC_XML.encode()), "nsc.xml", dt.date(2026, 12, 13))
    assert findings == []  # kendi ürettiğimiz dosya statik kurallara takılmamalı
    assert summary["debug_overrides"] is True
    assert summary["user_ca"] == []


def test_existing_config_is_never_overwritten(tmp_path: Path) -> None:
    nsc_path = tmp_path / "res/xml/network_security_config.xml"
    nsc_path.parent.mkdir(parents=True)
    nsc_path.write_text("<benim/>", encoding="utf-8")
    result = export_android_res(PEM, tmp_path / "res")
    assert (result.nsc, result.existing_nsc) == (None, nsc_path)
    assert nsc_path.read_text(encoding="utf-8") == "<benim/>"


@pytest.mark.parametrize("name", ["Aegis-CA.pem", "1ca.pem", "çA.pem"])
def test_invalid_resource_name(tmp_path: Path, name: str) -> None:
    with pytest.raises(ConfigError, match="kaynak adı"):
        export_android_res(PEM, tmp_path / name)
    with pytest.raises(ConfigError, match="res"):
        export_android_res(PEM, tmp_path / "src")


def test_cli_formats(tmp_path: Path, ca_dir: Path) -> None:
    def export(*args: str) -> str:
        result = runner.invoke(app, ["cert", "export", "--ca-dir", str(ca_dir), *args])
        assert result.exit_code == 0, result.output
        return result.output

    export("-f", "der", "-o", str(tmp_path / "x/ca.der"))
    assert (tmp_path / "x/ca.der").read_bytes() == DER
    export("-f", "pem", "-o", str(tmp_path / "ca.pem"))
    assert (tmp_path / "ca.pem").read_text(encoding="ascii") == PEM
    single = export("-o", str(tmp_path / "raw/aegis_debug_ca.pem"))
    assert "debug-overrides" in single  # yalnızca sertifika yazıldı: gereken XML ekranda
    first = export("-o", str(tmp_path / "res"))
    assert "networkSecurityConfig" in first
    assert "zaten var" in export("-o", str(tmp_path / "res"))


def test_cli_error_exit_code(tmp_path: Path, ca_dir: Path) -> None:
    result = runner.invoke(app, ["cert", "export", "--ca-dir", str(ca_dir), "-o", str(tmp_path / "src")])
    assert result.exit_code == 3
    assert "hata:" in result.output


def test_ca_is_created_once(tmp_path: Path) -> None:
    pytest.importorskip("mitmproxy")
    from aegis.network.ca import ensure_ca

    pem = ensure_ca(tmp_path / "yeni")
    assert "PRIVATE KEY" not in pem
    assert ensure_ca(tmp_path / "yeni") == pem
