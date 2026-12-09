"""`aegis run` — bileşenleri birleştiren kök (composition root), TDD-1 §18.3.

A2: yalnızca `--platform fake`. Sahte platform sanal saatle (`FakeClock`) çalışır: 60 saniyelik
koşu gerçek zamanda saniyeden kısa sürer ve aynı tohumla `events.jsonl` bayt bayt aynıdır.
Android sürücüsü A4'te bağlanır.
"""

from __future__ import annotations

import platform as host_platform
import signal
import sys
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from types import FrameType
from typing import Annotated, Any

import typer

from aegis import __version__
from aegis.core.clock import Clock, FakeClock, SystemClock
from aegis.core.config import RunConfig, config_sha256, default_config_dir, load_config
from aegis.core.errors import AegisError, ConfigError, ExitCode, exit_code_for
from aegis.core.events import EventWriter
from aegis.core.findings import Severity
from aegis.core.models import Platform, TargetSpec
from aegis.core.redaction import Redactor
from aegis.core.rundir import RunDir, create_run_dir, find_unfinished_runs
from aegis.core.seeds import RunContext, new_master_seed
from aegis.core.severity import load_severity_rules
from aegis.drivers.base import BaseDriver
from aegis.drivers.fake.app_model import load_app_model
from aegis.drivers.fake.driver import FakeDriver
from aegis.engine.orchestrator import Orchestrator, RunResult
from aegis.engine.strategies.registry import STRATEGIES
from aegis.oracles.crash import CrashOracle
from aegis.reporting.builder import SEVERITY_ORDER, build_report
from aegis.reporting.json_report import write_json_report

FALLBACK_STRATEGY = "random_walk"


class FailOn(StrEnum):
    CRITICAL = "critical"
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"
    INFO = "info"
    NONE = "none"


def run(
    artifact: Annotated[
        Path, typer.Option("--artifact", "-a", help="APK veya (fake) uygulama modeli YAML'ı.")
    ],
    platform: Annotated[Platform, typer.Option("--platform", "-p", help="Hedef platform.")] = Platform.FAKE,
    duration: Annotated[int | None, typer.Option("--duration", "-d", help="Toplam süre (sn).")] = None,
    seed: Annotated[int | None, typer.Option("--seed", help="Ana tohum (tekrarlanabilirlik).")] = None,
    mode: Annotated[str | None, typer.Option("--mode", "-m", help="quick | standard | aggressive")] = None,
    config_file: Annotated[
        Path | None, typer.Option("--config", "-c", help="Ek yapılandırma dosyası.")
    ] = None,
    out: Annotated[
        Path | None, typer.Option("--out", "-o", help="Rapor kök dizini (run.output_dir).")
    ] = None,
    strategy: Annotated[str | None, typer.Option("--strategy", help="Keşif stratejisi.")] = None,
    fail_on: Annotated[
        FailOn, typer.Option("--fail-on", help="Bu şiddet ve üstü bulguda çıkış 1.")
    ] = FailOn.HIGH,
) -> None:
    """Uygulamayı keşfeder, hataları arar ve rapor üretir."""
    try:
        code = _run(artifact, platform, duration, seed, mode, config_file, out, strategy, fail_on)
    except AegisError as exc:
        typer.echo(f"hata: {exc}", err=True)
        raise typer.Exit(exit_code_for(exc)) from exc
    raise typer.Exit(code)


def _run(
    artifact: Path,
    platform: Platform,
    duration: int | None,
    seed: int | None,
    mode: str | None,
    config_file: Path | None,
    out: Path | None,
    strategy_name: str | None,
    fail_on: FailOn,
) -> int:
    if platform is not Platform.FAKE:
        raise ConfigError(f"--platform {platform.value} henüz desteklenmiyor (Android sürücüsü A-Faz 4'te)")
    config = load_config(
        {
            "run.duration_s": duration,
            "run.master_seed": seed,
            "run.output_dir": str(out) if out else None,
            "explore.strategy": strategy_name,
        },
        config_file,
        mode,
    )
    clock: Clock = FakeClock() if platform is Platform.FAKE else SystemClock()
    model = load_app_model(artifact)
    driver: BaseDriver = FakeDriver(model, clock)
    master_seed = config.run.master_seed if config.run.master_seed is not None else new_master_seed()

    base = Path(config.run.output_dir)
    for unfinished in find_unfinished_runs(base):
        typer.echo(f"uyarı: önceki koşu temizlenmeden kapandı: {unfinished.root}", err=True)
    run_dir = create_run_dir(base, model.app_id, datetime.now(UTC))
    _write_manifest(run_dir, config, artifact, platform, master_seed)

    run_info: dict[str, Any] = {"artifact": artifact.as_posix()}
    requested = config.explore.strategy
    if requested in STRATEGIES:
        chosen = requested
    elif strategy_name is None:
        # Varsayılan (unvisited_first) A6'da gelecek; açık bir uyarıyla taban stratejiye düş.
        chosen = FALLBACK_STRATEGY
        run_info["strategy_requested"] = requested
        typer.echo(f"uyarı: strateji {requested!r} henüz yok, {chosen!r} kullanılıyor", err=True)
    else:
        STRATEGIES.get(requested)  # ConfigError: geçerli adları listeler
        raise AssertionError  # pragma: no cover

    severity = load_severity_rules(default_config_dir() / "severity_rules.yaml")
    with EventWriter(run_dir.events_path, clock) as writer:
        orchestrator = Orchestrator(
            driver=driver,
            oracles=[CrashOracle()],
            strategy=STRATEGIES.get(chosen)(driver.capabilities()),
            ctx=RunContext(master_seed, clock),
            writer=writer,
            config=config,
            severity=severity,
            target=TargetSpec(artifact_path=artifact, platform=platform, app_id=model.app_id),
            report_hook=lambda: _report(run_dir),
            run_info=run_info,
        )
        with _sigint(orchestrator):
            result = orchestrator.run()

    _print_summary(result, run_dir)
    if result.preflight_blocked:
        return int(ExitCode.PREFLIGHT_BLOCKED)
    if result.reason == "interrupted":
        return int(ExitCode.INTERRUPTED)
    if result.reason == "error":
        return int(ExitCode.TOOL_ERROR)
    return int(ExitCode.FINDINGS) if _over_threshold(result, fail_on) else int(ExitCode.OK)


def _report(run_dir: RunDir) -> None:
    # Yazıcı her satırdan sonra flush eder; rapor aynı süreçte dosyadan güvenle okunur.
    write_json_report(build_report(run_dir), run_dir)


def _over_threshold(result: RunResult, fail_on: FailOn) -> bool:
    if fail_on is FailOn.NONE:
        return False
    limit = SEVERITY_ORDER.index(Severity(fail_on.value))
    return any(SEVERITY_ORDER.index(f.severity) <= limit for f in result.findings)


def _write_manifest(
    run_dir: RunDir, config: RunConfig, artifact: Path, platform: Platform, seed: int
) -> None:
    redactor = Redactor(config.redaction.patterns, config.secret_values())
    run_dir.write_manifest(
        {
            "run_id": run_dir.run_id,
            "started_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "tool_version": __version__,
            "python": sys.version.split()[0],
            "host": {"os": host_platform.system(), "release": host_platform.release()},
            "platform": platform.value,
            "artifact": str(artifact),
            "master_seed": seed,
            "config_sha256": config_sha256(config),
            "config": redactor.redact_obj(config.model_dump(mode="json")),
        }
    )


def _print_summary(result: RunResult, run_dir: RunDir) -> None:
    typer.echo(
        f"koşu bitti ({result.reason}): {result.actions} aksiyon, {len(result.findings)} bulgu, "
        f"seed {result.master_seed}"
    )
    for finding in result.findings:
        typer.echo(
            f"  [{finding.severity.value}] {finding.finding_id} {finding.rule_id} ×{finding.occurrences}"
            f" — {finding.title}"
        )
    if result.error:
        typer.echo(f"motor hatası: {result.error}", err=True)
    if result.report_written:
        typer.echo(f"rapor: {run_dir.report_json_path}")


class _sigint:
    """Ctrl+C (TDD-1 §6.3): 1. aksiyon bitince dur + rapor; 2. raporu atla; 3. zorla çık."""

    def __init__(self, orchestrator: Orchestrator) -> None:
        self._orchestrator = orchestrator
        self._previous: Any = None

    def _handle(self, signum: int, frame: FrameType | None) -> None:
        if self._orchestrator.request_stop() >= 3:
            raise KeyboardInterrupt
        typer.echo(
            "\ndurduruluyor… (raporu atlamak için tekrar, zorla çıkmak için üçüncü kez Ctrl+C)", err=True
        )

    def __enter__(self) -> None:
        try:
            self._previous = signal.signal(signal.SIGINT, self._handle)
        except ValueError:  # ana thread değil (ör. testler)
            self._previous = None

    def __exit__(self, *exc: object) -> None:
        if self._previous is not None:
            signal.signal(signal.SIGINT, self._previous)
