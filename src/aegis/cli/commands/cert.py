"""`aegis cert export` — proxy CA'sını dışa aktarır (TDD-1 §18.3, TDD-2 §7.3)."""

from __future__ import annotations

from enum import StrEnum
from pathlib import Path
from typing import Annotated

import typer

from aegis.core.errors import AegisError, exit_code_for
from aegis.drivers.android.cert import MANIFEST_LINE, NSC_XML, export_android_res, pem_to_der
from aegis.network.ca import ensure_ca

app = typer.Typer(help="Ağ yakalama CA'sı.", no_args_is_help=True)


class CertFormat(StrEnum):
    ANDROID_RES = "android-res"
    PEM = "pem"
    DER = "der"


@app.callback()
def _root() -> None:
    """CA komutları."""


@app.command("export")
def export(
    out: Annotated[
        Path,
        typer.Option("--out", "-o", help="android-res: `res` dizini ya da .pem yolu; pem/der: dosya yolu."),
    ],
    fmt: Annotated[CertFormat, typer.Option("--format", "-f", help="Çıktı biçimi.")] = CertFormat.ANDROID_RES,
    ca_dir: Annotated[
        Path | None, typer.Option("--ca-dir", help="Proxy CA dizini (varsayılan ~/.aegis/mitm-ca).")
    ] = None,
) -> None:
    """CA sertifikasını yazar (yoksa üretir). Özel anahtar dışa aktarılmaz."""
    try:
        pem = ensure_ca(ca_dir)
        if fmt is CertFormat.ANDROID_RES:
            _android_res(pem, out)
            return
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(pem_to_der(pem) if fmt is CertFormat.DER else pem.encode("ascii"))
        typer.echo(f"yazıldı: {out}")
    except AegisError as exc:
        typer.echo(f"hata: {exc}", err=True)
        raise typer.Exit(exit_code_for(exc)) from exc


def _android_res(pem: str, out: Path) -> None:
    result = export_android_res(pem, out)
    typer.echo(f"yazıldı: {result.certificate}")
    if result.nsc is not None:
        typer.echo(f"yazıldı: {result.nsc}")
    else:
        where = f"{result.existing_nsc} zaten var, değiştirilmedi. " if result.existing_nsc else ""
        typer.echo(f"{where}Ağ güvenlik yapılandırmanızda şu `debug-overrides` bloğu olmalı:\n\n{NSC_XML}")
    typer.echo(f"debug manifest'inde (app/src/debug/AndroidManifest.xml) olmalı:\n  {MANIFEST_LINE}")
    typer.echo("not: sertifika bu bilgisayara özeldir; depoya eklemeyin, yalnızca debug source set'ine koyun")
