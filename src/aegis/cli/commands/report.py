"""`aegis report <koşu dizini> [--format html,json,sarif]` — raporu `events.jsonl`'dan yeniden üretir
(ADR 0003)."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

from aegis.core.rundir import RunDir
from aegis.reporting.builder import build_report
from aegis.reporting.html_report import write_html_report
from aegis.reporting.json_report import write_json_report
from aegis.reporting.sarif import write_sarif_report

FORMATS = ("html", "json", "sarif")


def report(
    run_dir: Annotated[Path, typer.Argument(help="Koşu dizini (events.jsonl içeren).")],
    fmt: Annotated[
        str, typer.Option("--format", "-f", help="Virgülle ayrılmış biçimler: html, json, sarif.")
    ] = "html,json",
) -> None:
    """Koşu dizinindeki olaylardan raporu (yeniden) üretir."""
    wanted = [f.strip().lower() for f in fmt.split(",") if f.strip()]
    unknown = [f for f in wanted if f not in FORMATS]
    if unknown or not wanted:
        typer.echo(
            f"bilinmeyen biçim: {', '.join(unknown) or '(boş)'}; geçerli: {', '.join(FORMATS)}", err=True
        )
        raise typer.Exit(2)
    rd = RunDir(run_dir)
    if not rd.events_path.is_file():
        typer.echo(f"events.jsonl bulunamadı: {rd.events_path}", err=True)
        raise typer.Exit(2)
    built = build_report(rd)
    if "json" in wanted:
        typer.echo(f"yazıldı: {write_json_report(built, rd)}")
    if "html" in wanted:
        typer.echo(f"yazıldı: {write_html_report(built, rd)}")
    if "sarif" in wanted:
        typer.echo(f"yazıldı: {write_sarif_report(built, rd)}")
