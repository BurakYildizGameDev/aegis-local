"""`aegis static --artifact X [--depth full] [--format json,html,sarif] [--suggest-scope]` — yalnızca statik
analiz (TDD-2 §8, §14). Cihaz gerekmez. Çıktı sıradan bir koşu dizinidir (`mode: static`): rapor, HTML,
SARIF ve `aegis diff` aynen çalışır; ipuçları `static/hints.json`'a yazılır."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated

import typer

from aegis.cli.commands.run import FailOn, over_threshold, static_lines, write_hints, write_run_manifest
from aegis.core.clock import SystemClock
from aegis.core.config import default_config_dir, load_config
from aegis.core.errors import AegisError, ConfigError, ExitCode, exit_code_for
from aegis.core.events import EventWriter
from aegis.core.models import Platform
from aegis.core.rundir import create_run_dir
from aegis.core.severity import load_severity_rules
from aegis.engine.static_phase import run_static_only, static_summary
from aegis.reporting.builder import build_report
from aegis.reporting.html_report import write_html_report
from aegis.reporting.json_report import write_json_report
from aegis.reporting.sarif import write_sarif_report
from aegis.static.android_apk import AndroidApkAnalyzer
from aegis.static.base import StaticContext, UnsafeArchive
from aegis.static.scope import suggest_scope

FORMATS = ("json", "html", "sarif")


def static(
    artifact: Annotated[Path, typer.Option("--artifact", "-a", help="APK (ya da split APK klasörü).")],
    depth: Annotated[
        str | None, typer.Option("--depth", help="manifest (saniyeler) | full (DEX kod kuralları).")
    ] = None,
    fmt: Annotated[
        str, typer.Option("--format", "-f", help="Virgülle ayrılmış: json, html, sarif.")
    ] = "json,html",
    timeout: Annotated[
        float | None, typer.Option("--timeout", help="full derinlik zaman sınırı (sn, static.timeout_s).")
    ] = None,
    suggest: Annotated[
        bool, typer.Option("--suggest-scope", help="Koddaki hostlardan scope.yaml taslağı yaz.")
    ] = False,
    config_file: Annotated[
        Path | None, typer.Option("--config", "-c", help="Ek yapılandırma dosyası.")
    ] = None,
    out: Annotated[
        Path | None, typer.Option("--out", "-o", help="Rapor kök dizini (run.output_dir).")
    ] = None,
    fail_on: Annotated[
        FailOn, typer.Option("--fail-on", help="Bu şiddet ve üstü bulguda çıkış 1.")
    ] = FailOn.HIGH,
) -> None:
    """Uygulamayı çalıştırmadan APK'yı analiz eder."""
    wanted = [f.strip().lower() for f in fmt.split(",") if f.strip()]
    unknown = [f for f in wanted if f not in FORMATS]
    if unknown:
        typer.echo(f"bilinmeyen biçim: {', '.join(unknown)}; geçerli: {', '.join(FORMATS)}", err=True)
        raise typer.Exit(2)
    try:
        code = _static(artifact, depth, wanted, timeout, suggest, config_file, out, fail_on)
    except UnsafeArchive as exc:
        typer.echo(f"hata: güvenli olmayan arşiv: {exc}", err=True)
        raise typer.Exit(int(ExitCode.CONFIG_ERROR)) from exc
    except AegisError as exc:
        typer.echo(f"hata: {exc}", err=True)
        raise typer.Exit(exit_code_for(exc)) from exc
    raise typer.Exit(code)


def _static(
    artifact: Path,
    depth: str | None,
    wanted: list[str],
    timeout: float | None,
    suggest: bool,
    config_file: Path | None,
    out: Path | None,
    fail_on: FailOn,
) -> int:
    if depth not in (None, "manifest", "full"):
        raise ConfigError(f"--depth {depth}: manifest ya da full olmalı")
    config = load_config(
        {"static.depth": depth, "static.timeout_s": timeout, "run.output_dir": str(out) if out else None},
        config_file,
    )
    if not artifact.exists():
        raise ConfigError(f"uygulama dosyası bulunamadı: {artifact}")
    analyzer = AndroidApkAnalyzer()
    ctx = StaticContext(config.static)
    result = analyzer.analyze(artifact, ctx)  # dizin oluşturmadan önce: APK değilse iz bırakmaz
    run_dir = create_run_dir(Path(config.run.output_dir), result.app.app_id, datetime.now(UTC))
    write_run_manifest(run_dir, config, artifact, Platform.ANDROID, 0, {"mode": "static"})
    clock = SystemClock()
    severity = load_severity_rules(default_config_dir() / "severity_rules.yaml")
    with EventWriter(run_dir.events_path, clock) as writer:
        run_static_only(
            lambda: result, writer, config, severity, clock, run_dir.root, {"artifact": artifact.as_posix()}
        )
    write_hints(run_dir, result.hints)
    report = build_report(run_dir)
    if "json" in wanted:
        write_json_report(report, run_dir)
    if "html" in wanted:
        write_html_report(report, run_dir)
    if "sarif" in wanted:
        write_sarif_report(report, run_dir, artifact.name)
    typer.echo(f"statik analiz bitti: {result.app.app_id} {result.app.version_name or ''}".rstrip())
    for line in static_lines(static_summary(result)):
        typer.echo(line)
    stats = result.stats
    typer.echo(f"  süre: manifest {stats.get('manifest_s')} sn, toplam {stats.get('total_s')} sn")
    for finding in report.findings:
        typer.echo(f"  [{finding.severity.value}] {finding.finding_id} {finding.rule_id}: {finding.title}")
    if suggest:
        path = run_dir.root / "scope.suggested.yaml"
        path.write_text(suggest_scope(result), encoding="utf-8")
        typer.echo(f"kapsam taslağı: {path} ({len(result.hints.candidate_hosts)} host)")
    typer.echo(f"rapor: {run_dir.root}")
    return int(ExitCode.FINDINGS) if over_threshold(report.findings, fail_on) else int(ExitCode.OK)
