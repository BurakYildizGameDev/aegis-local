"""`aegis report <koşu dizini> [--format html,json,sarif,junit] [--suppressions f.yaml]` — raporu
`events.jsonl`'dan yeniden üretir (ADR 0003). Bastırma dosyası verilirse koşununkinin yerini alır."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

from aegis.cli.commands.run import FailOn
from aegis.cli.output import (
    FORMAT_HELP,
    SUPPRESSIONS_HELP,
    parse_formats,
    print_suppressed,
    read_suppressions,
    save_suppressions,
    write_reports,
)
from aegis.core.errors import AegisError, ConfigError, exit_code_for
from aegis.core.rundir import RunDir
from aegis.reporting.builder import build_report


def report(
    run_dir: Annotated[Path, typer.Argument(help="Koşu dizini (events.jsonl içeren).")],
    fmt: Annotated[str, typer.Option("--format", "-f", help=FORMAT_HELP)] = "html,json",
    suppressions: Annotated[Path | None, typer.Option("--suppressions", help=SUPPRESSIONS_HELP)] = None,
    fail_on: Annotated[
        FailOn, typer.Option("--fail-on", help="JUnit'te bu şiddet ve üstü bulgu testi düşürür.")
    ] = FailOn.HIGH,
) -> None:
    """Koşu dizinindeki olaylardan raporu (yeniden) üretir."""
    rd = RunDir(run_dir)
    try:
        formats = parse_formats(fmt)
        if not rd.events_path.is_file():
            raise ConfigError(f"events.jsonl bulunamadı: {rd.events_path}")
        save_suppressions(rd, read_suppressions(suppressions, ""))
        built = build_report(rd)
    except AegisError as exc:
        typer.echo(f"hata: {exc}", err=True)
        raise typer.Exit(exit_code_for(exc)) from exc
    for path in write_reports(built, rd, formats, fail_on.severity):
        typer.echo(f"yazıldı: {path}")
    print_suppressed(built)
