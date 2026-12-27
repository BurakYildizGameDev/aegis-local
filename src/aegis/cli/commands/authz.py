"""`aegis authz --run <koşu> --scope <dosya> [--dry-run]` — bitmiş bir koşunun kaydından yetkilendirme testi
(TDD-1 §14.5, §18.3, ADR 0008).

GERÇEK sunucuya istek gönderir. Cihaz gerekmez: istekler koşunun `network/flows.jsonl` dosyasından,
kullanıcıların kimlikleri kapsam dosyasındaki `sessions` bölümünden gelir (yakalanan token'lar diske
yazılmaz). Çıktı kendi koşu dizinidir (`mode: authz`); kaynak koşu değişmez.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any

import typer

from aegis.cli.authz import NO_USER_B, build_tester, checked_scope
from aegis.cli.commands.run import FailOn, over_threshold, write_run_manifest
from aegis.cli.output import (
    FORMAT_HELP,
    SUPPRESSIONS_HELP,
    parse_formats,
    print_suppressed,
    read_suppressions,
    save_suppressions,
    write_reports,
)
from aegis.core.authz import AuthzIdentity
from aegis.core.clock import SystemClock
from aegis.core.config import default_config_dir, load_config
from aegis.core.errors import AegisError, ConfigError, ExitCode, ProxyError, exit_code_for
from aegis.core.events import EventWriter
from aegis.core.models import Platform
from aegis.core.rundir import RunDir, create_run_dir
from aegis.core.scope import ScopeConfig
from aegis.core.severity import load_severity_rules
from aegis.engine.authz_phase import run_authz_only
from aegis.evidence.store import EvidenceStore
from aegis.network.authz.planner import SKIP_REASONS, AuthzPlan
from aegis.network.proxy_manager import INSTALL_HINT, network_available
from aegis.reporting.builder import build_report


def authz(
    run_dir: Annotated[Path, typer.Option("--run", "-r", help="Ağ yakalamalı bir koşunun dizini.")],
    scope_file: Annotated[
        Path, typer.Option("--scope", "-s", help="Kapsam dosyası: yetki beyanı, izinli adresler, oturumlar.")
    ] = Path("config/scope.yaml"),
    dry_run: Annotated[
        bool, typer.Option("--dry-run", help="Yalnızca planı göster; hiçbir istek gönderme.")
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
    fmt: Annotated[str, typer.Option("--format", "-f", help=FORMAT_HELP)] = "json,html",
    suppressions: Annotated[Path | None, typer.Option("--suppressions", help=SUPPRESSIONS_HELP)] = None,
) -> None:
    """Başka kullanıcının kaydına erişilebiliyor mu? Yakalanan istekleri sunucuya yeniden gönderir."""
    try:
        formats = parse_formats(fmt)
        code = _authz(RunDir(run_dir), scope_file, dry_run, config_file, out, fail_on, formats, suppressions)
    except AegisError as exc:
        typer.echo(f"hata: {exc}", err=True)
        raise typer.Exit(exit_code_for(exc)) from exc
    raise typer.Exit(code)


def _authz(
    source: RunDir,
    scope_file: Path,
    dry_run: bool,
    config_file: Path | None,
    out: Path | None,
    fail_on: FailOn,
    formats: tuple[str, ...],
    suppressions: Path | None,
) -> int:
    scope = checked_scope(scope_file)
    flows_path = source.network_dir / "flows.jsonl"
    if not flows_path.is_file():
        raise ConfigError(
            f"{source.root}: ağ kaydı yok (network/flows.jsonl); koşuyu --enable-proxy ile yapın"
        )
    config = load_config(
        {"run.output_dir": str(out) if out else None, "authz.scope_file": str(scope_file)}, config_file
    )
    rules = read_suppressions(suppressions, config.report.suppressions_file)
    recorded = build_report(source) if source.events_path.is_file() else None
    app = recorded.run.app if recorded is not None else None
    device = recorded.run.device if recorded is not None else None
    clock = SystemClock()
    emulator = device is not None and device.is_emulator

    def tester(directory: Path) -> Any:
        return build_tester(config, scope, clock, flows_path, directory, emulator=emulator)

    if dry_run:
        for line in plan_lines(tester(source.network_dir).plan(), scope):
            typer.echo(line)
        return int(ExitCode.OK)
    if not network_available():
        raise ProxyError(INSTALL_HINT)
    if not scope.session_headers("user_a"):
        raise ConfigError(
            f"{scope_file}: sessions.user_a gerekli. Yakalanan token'lar diske yazılmaz; koşu içinde "
            "kendiliğinden denemek için `authz.enabled: true` kullanın"
        )
    if not scope.session_headers("user_b"):
        typer.echo(f"uyarı: {NO_USER_B}", err=True)
    app_id = app.app_id if app is not None else "authz"
    run_dir = create_run_dir(Path(config.run.output_dir), f"{app_id}_authz", datetime.now(UTC))
    write_run_manifest(
        run_dir,
        config,
        Path(),
        Platform.ANDROID,
        0,
        {"mode": "authz", "artifact": None, "source": str(source.root)},
    )
    save_suppressions(run_dir, rules)
    store = (
        EvidenceStore(run_dir.root, int(config.evidence.max_mb * 1024 * 1024), 0)
        if config.evidence.enabled
        else None
    )
    severity = load_severity_rules(default_config_dir() / "severity_rules.yaml")
    with EventWriter(run_dir.events_path, clock) as writer:
        outcome, _ = run_authz_only(
            tester(run_dir.network_dir),
            writer,
            config,
            severity,
            clock,
            store,
            app,
            {"source_run": source.run_id},
        )
    report = build_report(run_dir)
    write_reports(report, run_dir, ("json", *formats), fail_on.severity)
    for check in outcome.checks:
        statuses = ", ".join(
            f"{_WHO[who]} {answer.status or 'hata'}" for who, answer in check.answers.items()
        )
        typer.echo(f"  {check.method} {check.path_template}: {statuses} - {check.reason}")
    for line in authz_lines(outcome.summary):
        typer.echo(line)
    for finding in report.findings:
        typer.echo(f"  [{finding.severity.value}] {finding.finding_id} {finding.rule_id}: {finding.title}")
    print_suppressed(report)
    typer.echo(f"rapor: {run_dir.report_json_path}")
    return int(ExitCode.FINDINGS) if over_threshold(report.findings, fail_on) else int(ExitCode.OK)


_WHO = {AuthzIdentity.USER_A: "A", AuthzIdentity.USER_B: "B", AuthzIdentity.ANONYMOUS: "kimliksiz"}


def plan_lines(plan: AuthzPlan, scope: ScopeConfig) -> list[str]:
    tests = scope.network.active_tests
    total = sum(e.requests * len(e.examples) for e in plan.endpoints)
    lines = [f"plan: {len(plan.endpoints)} uç nokta, en çok {min(total, tests.max_requests)} istek"]
    for endpoint in plan.endpoints:
        variants = "A + B + kimliksiz" if endpoint.resource else "A + kimliksiz"
        lines.append(f"  {endpoint.label}  [{variants}]  {len(endpoint.examples)} örnek")
        lines += [f"      {example.path}" for example in endpoint.examples]
    if plan.skipped:
        lines.append("atlanan uç noktalar:")
        lines += [f"  {count} - {SKIP_REASONS[reason]}" for reason, count in plan.skipped.items()]
    lines.append(f"sınırlar: {tests.rate_limit_rps:g} istek/sn, toplam {tests.max_requests} istek")
    lines.append("kuru çalıştırma: hiçbir istek gönderilmedi")
    return lines


def authz_lines(summary: dict[str, Any] | None) -> list[str]:
    if not summary:
        return []
    line = (
        f"yetkilendirme: {summary['tested']}/{summary['planned']} uç nokta denendi, {summary['failed']} "
        f"açık, {summary['inconclusive']} sonuçsuz ({summary['requests']} istek)"
    )
    return [line if summary["user_b"] else f"{line}; ikinci kullanıcının kimliği yoktu"]
