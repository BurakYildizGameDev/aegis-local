"""A13.4 (ADR 0032): WireGuard istemci yapılandırması ve `aegis net wireguard`."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

pytest.importorskip("mitmproxy_rs")

from mitmproxy_rs import wireguard as rs

from aegis.cli.app import app
from aegis.cli.commands import net
from aegis.core.errors import ProxyError
from aegis.core.network import tunnel_name
from aegis.network.wireguard import client_config, ensure_keys

PKG = "com.aegis.target"


def test_config_is_stable_and_limited_to_the_app(tmp_path: Path) -> None:
    text = client_config(tmp_path, PKG, 51820)
    assert client_config(tmp_path, PKG, 51820) == text  # tünel cihaza bir kez eklenir
    server, client = ensure_keys(tmp_path)
    assert f"PublicKey = {rs.pubkey(server)}" in text
    assert server not in text  # sunucunun özel anahtarı cihaza gitmez
    assert f"PrivateKey = {client}" in text
    assert f"IncludedApplications = {PKG}\n" in text
    assert "Endpoint = 10.0.2.2:51820" in text


def test_broken_key_file_is_explained(tmp_path: Path) -> None:
    (tmp_path / "wireguard.conf").write_text("{}", encoding="utf-8")
    with pytest.raises(ProxyError, match="WireGuard anahtarları okunamadı"):
        ensure_keys(tmp_path)


def test_tunnel_name_fits_the_client() -> None:
    assert len(tunnel_name("com.example." + "a" * 80)) <= 15
    assert tunnel_name(PKG) != tunnel_name(PKG + ".debug")


def test_command_writes_config_without_printing_the_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(net, "default_ca_dir", lambda: tmp_path / "mitm-ca")
    result = CliRunner().invoke(app, ["net", "wireguard", "--package", PKG])
    assert result.exit_code == 0, result.output
    path = tmp_path / "wireguard" / f"{tunnel_name(PKG)}.conf"
    key = json.loads((tmp_path / "mitm-ca/wireguard.conf").read_text(encoding="utf-8"))["client_key"]
    assert key in path.read_text(encoding="utf-8")
    assert key not in result.output
    shown = CliRunner().invoke(app, ["net", "wireguard", "--package", PKG, "--show"])
    assert key in shown.output


@pytest.mark.parametrize("args", [[], ["--package", PKG, "--app", "x.apk"], ["--package", "a b\nPostUp=x"]])
def test_command_rejects_bad_input(args: list[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(net, "default_ca_dir", lambda: tmp_path / "mitm-ca")
    assert CliRunner().invoke(app, ["net", "wireguard", *args]).exit_code == 3
    assert not (tmp_path / "wireguard").exists()
