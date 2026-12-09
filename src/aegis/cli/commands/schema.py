"""`aegis schema export` — sözleşme şemalarını JSON Schema olarak yazar.

Üretilen dosyalar (`docs/schemas/`) depoda tutulur; CI `--check` ile koddan yeniden üretip
karşılaştırır. Şema değiştiğinde aynı PR'da bir ADR de değişmelidir (scripts/check_schema_adr.py).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated, Any

import typer
from pydantic import BaseModel

from aegis.core.config import RunConfig
from aegis.core.events import EVENT_FORMAT_VERSION, EVENT_KINDS, RunEvent
from aegis.core.models import SCHEMA_VERSION
from aegis.core.report import Report

app = typer.Typer(help="Sözleşme şemaları (report, events, config).", no_args_is_help=True)

DEFAULT_OUT = Path("docs/schemas")


def _schema(model: type[BaseModel], title: str, version: str) -> dict[str, Any]:
    schema = model.model_json_schema(mode="serialization")
    schema["title"] = title
    schema["$schema"] = "https://json-schema.org/draft/2020-12/schema"
    schema["x-aegis-version"] = version
    return schema


def build_schemas() -> dict[str, dict[str, Any]]:
    events = _schema(RunEvent, "AegisLocal events.jsonl satırı", str(EVENT_FORMAT_VERSION))
    events["properties"]["kind"]["enum"] = sorted(EVENT_KINDS)
    return {
        "report.schema.json": _schema(Report, "AegisLocal report.json", SCHEMA_VERSION),
        "events.schema.json": events,
        "config.schema.json": _schema(RunConfig, "AegisLocal yapılandırması", "1"),
    }


def render(schema: dict[str, Any]) -> str:
    return json.dumps(schema, indent=2, ensure_ascii=False, sort_keys=True) + "\n"


@app.command("export")
def export(
    out: Annotated[Path, typer.Option("--out", "-o", help="Çıktı dizini.")] = DEFAULT_OUT,
    check: Annotated[
        bool, typer.Option("--check", help="Yazma; dosyalar güncel değilse 1 ile çık (CI).")
    ] = False,
) -> None:
    """Şemaları yaz (veya --check ile güncel olduklarını doğrula)."""
    stale: list[str] = []
    for name, schema in build_schemas().items():
        path = out / name
        text = render(schema)
        current = path.read_text(encoding="utf-8") if path.is_file() else None
        if current == text:
            continue
        if check:
            stale.append(name)
            continue
        out.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
        typer.echo(f"yazıldı: {path}")
    if stale:
        typer.echo(
            f"şema güncel değil: {', '.join(stale)} → `uv run aegis schema export` çalıştırıp "
            "değişikliği bir ADR ile birlikte commit edin",
            err=True,
        )
        raise typer.Exit(1)
    if check:
        typer.echo("şemalar güncel")
