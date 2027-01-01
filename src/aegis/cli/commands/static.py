"""`aegis static --artifact X [--depth full] [--format json,html,sarif,junit] [--suggest-scope]` — yalnızca
statik analiz (TDD-2 §8, §14; Windows: ADR 0045; iOS: ADR 0051). Cihaz gerekmez. Çıktı sıradan bir koşu
dizinidir (`mode: static`): rapor, HTML, SARIF ve `aegis diff` aynen çalışır;
ipuçları `static/hints.json`'a yazılır."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated

import typer

from aegis.cli.commands.run import (
    WINDOWS_STATIC_DEPS,
    FailOn,
    load_windows_analyzer,
    over_threshold,
    static_lines,
    write_hints,
    write_run_manifest,
)
from aegis.cli.output import (
    FORMAT_HELP,
    SUPPRESSIONS_HELP,
    parse_formats,
    print_suppressed,
    read_suppressions,
    save_suppressions,
    write_reports,
)
from aegis.core.apk_package import PACKAGE_SUFFIXES
from aegis.core.clock import SystemClock
from aegis.core.config import default_config_dir, load_config
from aegis.core.errors import AegisError, ConfigError, ExitCode, exit_code_for
from aegis.core.events import EventWriter
from aegis.core.models import Platform
from aegis.core.rundir import create_run_dir
from aegis.core.severity import load_severity_rules
from aegis.engine.static_phase import run_static_only, static_summary
from aegis.reporting.builder import build_report
from aegis.static.android_apk import AndroidApkAnalyzer
from aegis.static.base import StaticAnalyzer, StaticContext, UnsafeArchive
from aegis.static.ios.analyzer import IosStaticAnalyzer
from aegis.static.scope import suggest_scope
from aegis.static.windows.model import SUPPORTED_SUFFIXES as WINDOWS_SUFFIXES


def static(
    artifact: Annotated[
        Path,
        typer.Option(
            "--artifact",
            "-a",
            help="APK (ya da split APK klasörü); Windows: .exe, .dll, .msi, .msix/.appx, klasör; "
            "iOS: .ipa, .app klasörü.",
        ),
    ],
    platform: Annotated[
        str, typer.Option("--platform", help="auto (uzantıdan), android, windows ya da ios.")
    ] = "auto",
    depth: Annotated[
        str | None, typer.Option("--depth", help="manifest (saniyeler) | full (DEX kod kuralları).")
    ] = None,
    fmt: Annotated[str, typer.Option("--format", "-f", help=FORMAT_HELP)] = "json,html",
    suppressions: Annotated[Path | None, typer.Option("--suppressions", help=SUPPRESSIONS_HELP)] = None,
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
    """Uygulamayı çalıştırmadan APK'yı, Windows uygulamasını ya da IPA'yı analiz eder."""
    try:
        wanted = parse_formats(fmt)
        code = _static(
            artifact, platform, depth, wanted, timeout, suggest, config_file, out, fail_on, suppressions
        )
    except UnsafeArchive as exc:
        typer.echo(f"hata: güvenli olmayan arşiv: {exc}", err=True)
        raise typer.Exit(int(ExitCode.CONFIG_ERROR)) from exc
    except AegisError as exc:
        typer.echo(f"hata: {exc}", err=True)
        raise typer.Exit(exit_code_for(exc)) from exc
    raise typer.Exit(code)


def static_platform(artifact: Path, requested: str = "auto") -> Platform:
    """`--platform auto`: `.apk`, APK paketi ya da APK klasörü Android; Windows uzantıları ya da PE içeren
    klasör Windows; `.ipa` ya da `.app` klasörü iOS."""
    if requested in ("android", "windows", "ios"):
        return Platform(requested)
    if requested != "auto":
        raise ConfigError(f"--platform {requested}: auto, android, windows ya da ios olmalı")
    suffix = artifact.suffix.lower()
    if suffix == ".apk" or suffix in PACKAGE_SUFFIXES:
        return Platform.ANDROID
    if suffix in WINDOWS_SUFFIXES:
        return Platform.WINDOWS
    if suffix == ".ipa" or (suffix == ".app" and (artifact / "Info.plist").is_file()):
        return Platform.IOS
    if artifact.is_dir():
        if any(artifact.glob("*.apk")):
            return Platform.ANDROID
        if (artifact / "AppxManifest.xml").is_file() or any(
            p.suffix.lower() in WINDOWS_SUFFIXES for p in artifact.rglob("*") if p.is_file()
        ):
            return Platform.WINDOWS
    raise ConfigError(f"{artifact}: platform anlaşılamadı; --platform android|windows|ios verin")


def _static(
    artifact: Path,
    platform_opt: str,
    depth: str | None,
    wanted: tuple[str, ...],
    timeout: float | None,
    suggest: bool,
    config_file: Path | None,
    out: Path | None,
    fail_on: FailOn,
    suppressions: Path | None,
) -> int:
    if depth not in (None, "manifest", "full"):
        raise ConfigError(f"--depth {depth}: manifest ya da full olmalı")
    config = load_config(
        {"static.depth": depth, "static.timeout_s": timeout, "run.output_dir": str(out) if out else None},
        config_file,
    )
    rules = read_suppressions(suppressions, config.report.suppressions_file)
    if not artifact.exists():
        raise ConfigError(f"uygulama dosyası bulunamadı: {artifact}")
    platform = static_platform(artifact, platform_opt)
    analyzer: StaticAnalyzer | None
    if platform is Platform.ANDROID:
        analyzer = AndroidApkAnalyzer()
    elif platform is Platform.IOS:
        analyzer = IosStaticAnalyzer()
    else:
        analyzer = load_windows_analyzer()
    if analyzer is None:
        raise ConfigError(WINDOWS_STATIC_DEPS)
    ctx = StaticContext(config.static)
    result = analyzer.analyze(artifact, ctx)  # dizin oluşturmadan önce: geçersiz girdi iz bırakmaz
    run_dir = create_run_dir(Path(config.run.output_dir), result.app.app_id, datetime.now(UTC))
    write_run_manifest(run_dir, config, artifact, platform, 0, {"mode": "static"})
    save_suppressions(run_dir, rules)
    clock = SystemClock()
    severity = load_severity_rules(default_config_dir() / "severity_rules.yaml")
    with EventWriter(run_dir.events_path, clock) as writer:
        run_static_only(
            lambda: result,
            writer,
            config,
            severity,
            clock,
            run_dir.root,
            {"artifact": artifact.as_posix(), "platform": platform.value},
        )
    write_hints(run_dir, result.hints)
    report = build_report(run_dir)
    write_reports(report, run_dir, wanted, fail_on.severity, artifact.name)
    typer.echo(f"statik analiz bitti: {result.app.app_id} {result.app.version_name or ''}".rstrip())
    for line in static_lines(static_summary(result)):
        typer.echo(line)
    stats = result.stats
    if "manifest_s" in stats:
        typer.echo(f"  süre: manifest {stats.get('manifest_s')} sn, toplam {stats.get('total_s')} sn")
    else:
        typer.echo(f"  süre: toplam {stats.get('total_s')} sn")
    for finding in report.findings:
        typer.echo(f"  [{finding.severity.value}] {finding.finding_id} {finding.rule_id}: {finding.title}")
    print_suppressed(report)
    if suggest:
        path = run_dir.root / "scope.suggested.yaml"
        path.write_text(suggest_scope(result), encoding="utf-8")
        typer.echo(f"kapsam taslağı: {path} ({len(result.hints.candidate_hosts)} host)")
    typer.echo(f"rapor: {run_dir.root}")
    return int(ExitCode.FINDINGS) if over_threshold(report.findings, fail_on) else int(ExitCode.OK)
