"""`aegis payloads list|validate` — fuzz payload kütüphanesi (TDD-1 §8.2)."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

from aegis.core.errors import ConfigError
from aegis.engine.component_fuzzer import load_extra_dictionary
from aegis.engine.payloads import PayloadLibrary, generate, load_library, resolve_payload_path

app = typer.Typer(help="Fuzz payload kütüphanesi.", no_args_is_help=True)

FileOption = Annotated[
    list[Path] | None,
    typer.Option(
        "--file",
        "-f",
        help="Payload dosyası (tekrarlanabilir). Varsayılan: fuzz_payloads.yaml + prompt_injection.yaml.",
    ),
]


def _load(files: list[Path] | None) -> PayloadLibrary:
    paths = files or [
        resolve_payload_path("payloads/fuzz_payloads.yaml"),
        resolve_payload_path("payloads/prompt_injection.yaml"),
    ]
    return load_library(*paths)


def _preview(value: str) -> str:
    text = value.encode("unicode_escape").decode("ascii") if not value.isprintable() else value
    return text if len(text) <= 40 else f"{text[:37]}…"


@app.command("list")
def list_payloads(
    files: FileOption = None,
    category: Annotated[str | None, typer.Option("--category", "-c", help="Yalnızca bu kategori.")] = None,
) -> None:
    """Payload'ları kimlik, kategori, hedef alan tipleri ve örnek değerle listeler."""
    try:
        library = _load(files)
    except ConfigError as exc:
        typer.echo(f"hata: {exc}", err=True)
        raise typer.Exit(2) from exc
    for spec in library.payloads:
        if category and spec.category != category:
            continue
        sample = generate(spec, 0, lambda kind: "AGC-000000-0001-00").value
        ui = "" if spec.ui_injectable else "  [UI'a gönderilmez]"
        typer.echo(
            f"{spec.id:28} {spec.category:16} {','.join(spec.targets):24} "
            f"{len(sample):>6} kr  {_preview(sample)}{ui}"
        )


@app.command("validate")
def validate(files: FileOption = None) -> None:
    """Dosyaları şemayla doğrular (varsayılanlarda extra sözlüğü dahil); hata varsa çıkış kodu 2."""
    try:
        library = _load(files)
        extras = None if files else load_extra_dictionary(resolve_payload_path("payloads/intent_extras.yaml"))
    except ConfigError as exc:
        typer.echo(f"geçersiz: {exc}", err=True)
        raise typer.Exit(2) from exc
    categories = sorted({p.category for p in library.payloads})
    blocked = sum(1 for p in library.payloads if not p.ui_injectable)
    typer.echo(
        f"geçerli: {len(library)} payload, {len(categories)} kategori ({', '.join(categories)}); "
        f"{blocked} tanesi UI'a gönderilmez"
    )
    if extras is not None:
        typer.echo(
            f"geçerli: extra sözlüğü — {len(extras.keys)} anahtar, {len(extras.mutations)} mutasyon, "
            f"{len(extras.links.segments) + len(extras.links.queries)} deep link mutasyonu"
        )
