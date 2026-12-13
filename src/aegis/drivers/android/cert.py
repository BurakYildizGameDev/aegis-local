"""Proxy CA'sını Android projesine koymak — TDD-2 §7.3, ADR 0014 (`debug_overrides`).

CA debug build'e gömülür: cihazda kurulum gerekmez ve `debug-overrides` yalnızca `android:debuggable=true`
iken etkin olduğundan release build değişmez.
"""

from __future__ import annotations

import ssl
from dataclasses import dataclass
from pathlib import Path

from aegis.core.errors import ConfigError

RAW_NAME = "aegis_debug_ca"
NSC_NAME = "network_security_config"
MANIFEST_LINE = f'<application android:networkSecurityConfig="@xml/{NSC_NAME}" />'
NSC_XML = f"""<?xml version="1.0" encoding="utf-8"?>
<!-- Yalnızca debug source set'ine koyun. debug-overrides release build'de etkisizdir. -->
<network-security-config>
    <debug-overrides>
        <trust-anchors>
            <certificates src="@raw/{RAW_NAME}" />
            <certificates src="user" />
            <certificates src="system" />
        </trust-anchors>
    </debug-overrides>
</network-security-config>
"""


@dataclass(frozen=True)
class ResExport:
    certificate: Path
    nsc: Path | None  # yazılan dosya
    existing_nsc: Path | None  # zaten vardı, dokunulmadı


def pem_to_der(pem: str) -> bytes:
    return ssl.PEM_cert_to_DER_cert(pem)


def export_android_res(pem: str, out: Path) -> ResExport:
    """`out` bir `.pem`/`.crt` dosyasıysa yalnızca sertifika; `res` diziniyse `raw/` ve `xml/` yazılır.
    Var olan ağ güvenlik yapılandırması değiştirilmez: projenin kendi kuralları kaybolmamalı."""
    if out.suffix.lower() in {".pem", ".crt", ".cer"}:
        _check_resource_name(out)
        _write(out, pem)
        return ResExport(out, None, None)
    if out.name != "res":
        raise ConfigError(
            f"{out}: `res` dizini (ör. app/src/debug/res) ya da .pem dosya yolu bekleniyor (--out)"
        )
    certificate = out / "raw" / f"{RAW_NAME}.pem"
    _write(certificate, pem)
    nsc = out / "xml" / f"{NSC_NAME}.xml"
    if nsc.exists():
        return ResExport(certificate, None, nsc)
    _write(nsc, NSC_XML)
    return ResExport(certificate, nsc, None)


def _check_resource_name(path: Path) -> None:
    stem = path.stem
    if not (
        stem.isascii() and stem.replace("_", "a").isalnum() and stem == stem.lower() and stem[0].isalpha()
    ):
        raise ConfigError(f"{path.name}: Android kaynak adı yalnızca küçük harf, rakam ve _ içerebilir")


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")
