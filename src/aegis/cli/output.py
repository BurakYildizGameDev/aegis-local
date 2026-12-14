"""Rapor çıktıları: biçim seçimi, bastırma dosyası, dosyaların yazılması (bütün koşu komutlarında ortak)."""

from __future__ import annotations

from pathlib import Path

import typer

from aegis.core.errors import ConfigError
from aegis.core.findings import Severity
from aegis.core.report import Report
from aegis.core.rundir import RunDir
from aegis.core.suppressions import SuppressionFile, load_suppressions
from aegis.reporting.html_report import write_html_report
from aegis.reporting.json_report import write_json_report
from aegis.reporting.junit import write_junit_report
from aegis.reporting.sarif import write_sarif_report

FORMATS = ("json", "html", "sarif", "junit")
FORMAT_HELP = "Virgülle ayrılmış biçimler: json, html, sarif, junit."
SUPPRESSIONS_HELP = "Bilinen bulguları gerekçesiyle bastıran dosya (suppressions.yaml)."


def parse_formats(text: str) -> tuple[str, ...]:
    wanted = tuple(dict.fromkeys(f.strip().lower() for f in text.split(",") if f.strip()))
    unknown = [f for f in wanted if f not in FORMATS]
    if unknown or not wanted:
        raise ConfigError(f"bilinmeyen biçim: {', '.join(unknown) or '(boş)'}; geçerli: {', '.join(FORMATS)}")
    return wanted


def read_suppressions(given: Path | None, configured: str) -> SuppressionFile | None:
    """Koşu başlamadan okunur: hatalı dosya uzun bir koşunun sonunda fark edilmesin."""
    path = given or (Path(configured) if configured else None)
    return load_suppressions(path) if path is not None else None


def save_suppressions(run_dir: RunDir, rules: SuppressionFile | None) -> None:
    """Kurallar koşu dizinine kopyalanır: rapor sonradan yeniden üretildiğinde aynı çıkar (ADR 0035)."""
    if rules is not None:
        run_dir.suppressions_path.write_text(
            rules.model_dump_json(indent=2, exclude_none=True) + "\n", encoding="utf-8", newline="\n"
        )


def write_reports(
    report: Report,
    run_dir: RunDir,
    formats: tuple[str, ...],
    fail_on: Severity | None,
    artifact: str | None = None,
) -> list[Path]:
    written = []
    if "json" in formats:
        written.append(write_json_report(report, run_dir))
    if "html" in formats:
        written.append(write_html_report(report, run_dir))
    if "sarif" in formats:
        written.append(write_sarif_report(report, run_dir, artifact))
    if "junit" in formats:
        written.append(write_junit_report(report, run_dir, fail_on))
    return written


def print_suppressed(report: Report) -> None:
    for item in report.suppressed:
        f = item.finding
        typer.echo(f"  [bastırıldı] {f.finding_id} {f.rule_id}: {f.title} ({item.reason})")
