"""`aegis run` — bileşenleri birleştiren kök (composition root), TDD-1 §18.3.

- `--platform fake`: sanal saatle (`FakeClock`) çalışır; 60 saniyelik koşu gerçek zamanda saniyeden
  kısa sürer ve aynı tohumla `events.jsonl` bayt bayt aynıdır.
- `--platform android` (A4): APK meta verisi → koşu dizini → cihaz seçimi (gerekirse `--avd` ile
  emülatör başlatılır; `run.json`'a `emulator_owned` yazılır) → `AndroidDriver`. Emülatörü araç
  başlattıysa koşu sonunda kapatılır; kullanıcının açık emülatörüne dokunulmaz.
"""

from __future__ import annotations

import json
import platform as host_platform
import signal
import sys
from collections.abc import Sequence
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from types import FrameType
from typing import Annotated, Any

import typer

from aegis import __version__
from aegis.cli.authz import NO_USER_B, authz_scope, build_tester, has_user_b
from aegis.cli.metrics import Metrics
from aegis.cli.network import build_capture, capture_wanted, first_party_hosts, network_oracles
from aegis.cli.output import (
    FORMAT_HELP,
    SUPPRESSIONS_HELP,
    parse_formats,
    print_suppressed,
    read_suppressions,
    save_suppressions,
    write_reports,
)
from aegis.core.clock import Clock, FakeClock, SystemClock
from aegis.core.config import RunConfig, config_sha256, default_config_dir, load_config
from aegis.core.errors import AegisError, ConfigError, ExitCode, exit_code_for
from aegis.core.events import EventWriter
from aegis.core.findings import Finding, Severity
from aegis.core.hints import DynamicHints, StaticResult
from aegis.core.models import Platform, TargetSpec
from aegis.core.redaction import Redactor
from aegis.core.report import Report
from aegis.core.rundir import RunDir, create_run_dir, find_unfinished_runs
from aegis.core.scope import ScopeConfig
from aegis.core.seeds import RunContext, new_master_seed
from aegis.core.severity import load_severity_rules
from aegis.drivers.android.adb import AdbClient
from aegis.drivers.android.device_select import select_device
from aegis.drivers.android.device_state import unrestored_guard
from aegis.drivers.android.driver import AndroidDriver
from aegis.drivers.android.emulator import (
    EmulatorHandle,
    death_note,
    find_running,
    kill,
    start_avd,
    wait_boot,
)
from aegis.drivers.android.install import ApkMeta, read_apk_meta
from aegis.drivers.android.sdk import find_sdk_tools
from aegis.drivers.base import BaseDriver
from aegis.drivers.fake.app_model import load_app_model
from aegis.drivers.fake.driver import FakeDriver
from aegis.drivers.ios.app import read_app
from aegis.drivers.ios.driver import IosDriver
from aegis.drivers.rpc.client import RpcDriverClient
from aegis.drivers.windows.driver import WindowsDriver
from aegis.drivers.windows.process import LaunchPlan, resolve_launch
from aegis.drivers.windows.shortcut import find_app_path
from aegis.drivers.windows.wer import unrestored_windows_run
from aegis.engine.budget import build_phase_plan
from aegis.engine.component_fuzzer import ComponentSetup, load_extra_dictionary
from aegis.engine.orchestrator import Orchestrator, RunResult
from aegis.engine.payloads import PayloadLibrary, load_library, resolve_payload_path
from aegis.engine.state_machine import RunState
from aegis.engine.strategies.registry import STRATEGIES
from aegis.engine.win_surface import WinSurfaceSetup
from aegis.oracles.anr import AnrOracle
from aegis.oracles.base import Oracle
from aegis.oracles.blank_screen import BlankScreenOracle
from aegis.oracles.canary_leak import CanaryLeakOracle
from aegis.oracles.cpu_hang import CpuHangOracle
from aegis.oracles.crash import CrashOracle
from aegis.oracles.deep_link import DeepLinkRedirectOracle
from aegis.oracles.error_dialog import ErrorDialogOracle
from aegis.oracles.form_state import FormStateOracle
from aegis.oracles.frozen_picture import FrozenPictureOracle
from aegis.oracles.handle_trend import HandleTrendOracle
from aegis.oracles.input_length import InputLengthOracle
from aegis.oracles.memory_trend import MemoryTrendOracle
from aegis.oracles.offline_ads import OfflineAdsOracle
from aegis.oracles.process_death import ProcessDeathOracle
from aegis.oracles.provider import ProviderLeakOracle
from aegis.oracles.save_file import SaveFileOracle
from aegis.oracles.slow_start import SlowStartOracle
from aegis.oracles.small_taps import SmallTapsOracle
from aegis.oracles.storage_plaintext import StoragePlaintextOracle
from aegis.oracles.ui_stuck import UiStuckOracle
from aegis.oracles.unnamed_taps import UnnamedTapsOracle
from aegis.reporting.builder import SEVERITY_ORDER, build_report
from aegis.static.android_apk import AndroidApkAnalyzer
from aegis.static.base import StaticAnalyzer, StaticContext
from aegis.static.ios.analyzer import IosStaticAnalyzer

FALLBACK_STRATEGY = "random_walk"


def load_run_payloads(config: RunConfig) -> PayloadLibrary:
    """`fuzz.payload_file` (+ varsa `prompt_injection_file`); hatalı dosya koşuyu başlatmaz."""
    paths = [resolve_payload_path(config.fuzz.payload_file)]
    if config.fuzz.prompt_injection_file:
        paths.append(resolve_payload_path(config.fuzz.prompt_injection_file))
    return load_library(*paths)


def component_setup(config: RunConfig) -> ComponentSetup:
    """(A12) COMPONENTS fazının yapılandırması ve extra sözlüğü; hatalı dosya koşuyu başlatmaz."""
    components = config.platform.android.components
    return ComponentSetup(
        config=components,
        extras=load_extra_dictionary(resolve_payload_path(components.extras_file)),
        library_prefixes=tuple(config.static.ignore_packages),
    )


def surface_setup(config: RunConfig, run_dir: RunDir) -> WinSurfaceSetup:
    surface = config.platform.windows.surface
    components = config.platform.android.components
    return WinSurfaceSetup(
        config=surface,
        links=load_extra_dictionary(resolve_payload_path(components.extras_file)).links,
        # Mutlak yol: uygulama kendi klasöründe çalışır, göreli yol orada çözülürdü (--out göreliyse).
        files_dir=(run_dir.scratch_dir / "surface_files").resolve(),
    )


def default_oracles(network: bool = False, first_party: Sequence[str] = ()) -> list[Oracle]:
    """Koşu başına taze oracle örnekleri; yeteneği eksik olanları motor kapatır (ADR 0005)."""
    return [
        *(network_oracles(first_party) if network else []),
        CrashOracle(),
        AnrOracle(),
        ProcessDeathOracle(),
        MemoryTrendOracle(),
        SlowStartOracle(),
        HandleTrendOracle(),
        CpuHangOracle(),
        UiStuckOracle(),
        BlankScreenOracle(),
        OfflineAdsOracle(),
        FrozenPictureOracle(),
        SaveFileOracle(),
        FormStateOracle(),
        UnnamedTapsOracle(),
        SmallTapsOracle(),
        ErrorDialogOracle(),
        InputLengthOracle(),
        CanaryLeakOracle(),
        StoragePlaintextOracle(),
        DeepLinkRedirectOracle(),
        ProviderLeakOracle(),
    ]


class FailOn(StrEnum):
    CRITICAL = "critical"
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"
    INFO = "info"
    NONE = "none"

    @property
    def severity(self) -> Severity | None:
        return None if self is FailOn.NONE else Severity(self.value)


def run(
    artifact: Annotated[
        Path,
        typer.Option(
            "--artifact", "-a", help="APK, Windows uygulaması, iOS simülatör .app'i ya da fake YAML."
        ),
    ],
    platform: Annotated[Platform, typer.Option("--platform", "-p", help="Hedef platform.")] = Platform.FAKE,
    app_id: Annotated[str | None, typer.Option("--app-id", help="Windows AUMID veya uygulama yolu.")] = None,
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
    device: Annotated[str | None, typer.Option("--device", help="Android cihaz seri numarası.")] = None,
    avd: Annotated[
        str | None, typer.Option("--avd", help="Cihaz yoksa başlatılacak AVD (ör. aegis34).")
    ] = None,
    static: Annotated[
        bool | None,
        typer.Option("--static/--no-static", help="Android: koşudan önce APK statik analizi (STATIC fazı)."),
    ] = None,
    enable_proxy: Annotated[
        bool | None,
        typer.Option(
            "--enable-proxy/--no-proxy",
            help="Uygulamanın HTTP(S) trafiğini yakala (Android, Windows).",
        ),
    ] = None,
    enable_proxy_chaos: Annotated[
        bool | None,
        typer.Option(
            "--enable-proxy-chaos/--no-proxy-chaos",
            help="Sunucu yanıtlarını ayrı bir fazda bilerek boz; --enable-proxy'yi de açar.",
        ),
    ] = None,
    chaos_rules: Annotated[
        Path | None,
        typer.Option("--chaos-rules", help="Kaos kuralları dosyası (varsayılan: payloads/chaos_rules.yaml)."),
    ] = None,
    offline_mock: Annotated[
        Path | None,
        typer.Option(
            "--offline-mock",
            help="Sunucu yerine önceki bir koşunun kaydından yanıt ver (network/flows.mitm); "
            "--enable-proxy'yi de açar.",
        ),
    ] = None,
    fmt: Annotated[str, typer.Option("--format", "-f", help=FORMAT_HELP)] = "json,html",
    suppressions: Annotated[Path | None, typer.Option("--suppressions", help=SUPPRESSIONS_HELP)] = None,
    driver_endpoint: Annotated[
        str | None, typer.Option("--driver-endpoint", help="Uzak ajan (host:port); sürücü orada çalışır.")
    ] = None,
    token_file: Annotated[
        Path | None, typer.Option("--token-file", help="--driver-endpoint için ajanın token dosyası.")
    ] = None,
    share_dir: Annotated[Path | None, typer.Option("--share-dir", help="Ajanla paylaşılan klasör.")] = None,
    allow_unisolated: Annotated[
        bool,
        typer.Option("--allow-unisolated", help="Windows'ta gerçek masaüstüne girdi göndermeyi onayla."),
    ] = False,
    allow_clear_data: Annotated[
        bool,
        typer.Option(
            "--allow-clear-data",
            help="Kurulu Windows uygulamasının yapılandırılmış verisini silmeye izin ver.",
        ),
    ] = False,
    allow_install: Annotated[
        bool,
        typer.Option(
            "--allow-install",
            help="MSI/MSIX kurucusunu çalıştırmaya izin ver (yalnız tek kullanımlık Windows makinesi).",
        ),
    ] = False,
) -> None:
    """Uygulamayı keşfeder, hataları arar ve rapor üretir."""
    try:
        code = _run(
            artifact,
            platform,
            duration,
            seed,
            mode,
            config_file,
            out,
            strategy,
            fail_on,
            device,
            avd,
            static,
            enable_proxy,
            enable_proxy_chaos,
            chaos_rules,
            offline_mock,
            fmt,
            suppressions,
            driver_endpoint,
            token_file,
            share_dir,
            app_id,
            allow_unisolated,
            allow_clear_data,
            allow_install,
        )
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
    device: str | None = None,
    avd: str | None = None,
    static: bool | None = None,
    enable_proxy: bool | None = None,
    enable_proxy_chaos: bool | None = None,
    chaos_rules: Path | None = None,
    offline_mock: Path | None = None,
    fmt: str = "json,html",
    suppressions: Path | None = None,
    driver_endpoint: str | None = None,
    token_file: Path | None = None,
    share_dir: Path | None = None,
    app_id: str | None = None,
    allow_unisolated: bool = False,
    allow_clear_data: bool = False,
    allow_install: bool = False,
) -> int:
    formats = parse_formats(fmt)
    if app_id is not None and platform is not Platform.WINDOWS:
        raise ConfigError("--app-id yalnızca --platform windows ile kullanılabilir")
    if platform is not Platform.ANDROID and (device or avd):
        raise ConfigError("--device ve --avd yalnızca --platform android ile kullanılabilir")
    if platform is not Platform.WINDOWS and (allow_unisolated or allow_clear_data or allow_install):
        raise ConfigError(
            "--allow-unisolated, --allow-clear-data ve --allow-install yalnızca --platform windows ile "
            "kullanılabilir"
        )
    if platform is Platform.IOS and driver_endpoint:
        raise ConfigError("--driver-endpoint iOS'ta desteklenmiyor; komutu Mac'te çalıştırın")
    config = load_config(
        {
            "run.duration_s": duration,
            "run.master_seed": seed,
            "run.output_dir": str(out) if out else None,
            "explore.strategy": strategy_name,
            "platform.android.device_serial": device,
            "platform.android.avd_name": avd,
            "static.enabled": static,
            "network.enabled": True
            if enable_proxy is None and (enable_proxy_chaos or offline_mock)
            else enable_proxy,
            "network.offline_mock.file": str(offline_mock.resolve()) if offline_mock else None,
            "network.chaos.enabled": enable_proxy_chaos,
            "network.chaos.rules_file": str(chaos_rules.resolve()) if chaos_rules else None,
        },
        config_file,
        mode,
    )
    if platform is Platform.WINDOWS:
        artifact = _windows_artifact(artifact, config.platform.windows.launch, driver_endpoint is not None)
    rules = read_suppressions(suppressions, config.report.suppressions_file)
    if platform is Platform.WINDOWS and config.network.enabled and driver_endpoint:
        raise ConfigError("Windows ağ yakalaması uzak ajanla çalışmaz; aracı test makinesinde çalıştırın")
    wants_capture = capture_wanted(config, platform)
    scope = authz_scope(config)
    if scope is not None and not has_user_b(config, scope):
        typer.echo(f"uyarı: {NO_USER_B}", err=True)
    if config.network.chaos.enabled and RunState.NET_CHAOS not in {s.phase for s in build_phase_plan(config)}:
        typer.echo("uyarı: bu faz planında ağ kaosu yok (quick modu ya da --no-proxy)", err=True)
    master_seed = config.run.master_seed if config.run.master_seed is not None else new_master_seed()
    base = Path(config.run.output_dir)
    unfinished = find_unfinished_runs(base)
    for run_dir_old in unfinished:
        typer.echo(f"uyarı: önceki koşu temizlenmeden kapandı: {run_dir_old.root}", err=True)

    # Uzak sürücü gerçek zamanda çalışır; ajanın saati el sıkışmada bu saate eşitlenir (ADR 0040, karar 8).
    clock: Clock = FakeClock() if platform is Platform.FAKE and not driver_endpoint else SystemClock()
    ctx = RunContext(master_seed, clock)
    emulator: EmulatorHandle | None = None
    manifest_extra: dict[str, Any] = {}
    target_app_id: str | None = None
    driver: BaseDriver
    metrics = Metrics(clock)
    if platform is Platform.FAKE:
        model = load_app_model(artifact)
        app_id = model.app_id
        run_dir = create_run_dir(base, app_id, datetime.now(UTC))
        if driver_endpoint:
            driver = _remote_driver(
                driver_endpoint, token_file, clock, share_dir, config, master_seed, run_dir, artifact
            )
        else:
            driver = FakeDriver(model, clock)
    elif platform is Platform.ANDROID:
        meta = read_apk_meta(artifact)
        app_id = meta.package
        run_dir = create_run_dir(base, app_id, datetime.now(UTC))
        if driver_endpoint:
            driver = _remote_driver(
                driver_endpoint, token_file, clock, share_dir, config, master_seed, run_dir, artifact
            )
            manifest_extra = {"device": f"remote:{driver_endpoint}", "emulator_owned": False, "avd": None}
        else:
            started = clock.now()
            adb, emulator = _android_device(config, run_dir)
            if emulator is not None and emulator.owned:
                metrics.add("emulator_boot", clock.now() - started)
            manifest_extra = {
                "device": adb.serial,
                "emulator_owned": bool(emulator and emulator.owned),
                "avd": emulator.avd if emulator else None,
            }
            driver = _android_driver(
                adb,
                config,
                ctx,
                run_dir,
                meta,
                [r.root for r in unfinished if unrestored_guard(r.guard_path)],
            )
    elif platform is Platform.IOS:
        app_id = read_app(artifact).bundle_id
        run_dir = create_run_dir(base, app_id, datetime.now(UTC))
        driver = IosDriver(config, clock, run_dir.root, run_dir.run_id)
        manifest_extra = {"device": config.platform.ios.simulator or "ios-simulator"}
    else:
        # Uzak koşuda kurulum iznini ajan verir (`aegis agent serve --allow-install`).
        launch_plan = resolve_launch(
            artifact,
            app_id,
            config.platform.windows.launch,
            allow_install=allow_install or driver_endpoint is not None,
        )
        config_app = launch_plan.app_name
        run_dir = create_run_dir(base, config_app, datetime.now(UTC))
        if driver_endpoint:
            driver = _remote_driver(
                driver_endpoint, token_file, clock, share_dir, config, master_seed, run_dir, artifact
            )
        else:
            driver = _windows_driver(
                config,
                clock,
                run_dir,
                launch_plan,
                allow_unisolated,
                allow_clear_data,
                [r.root for r in unfinished if unrestored_windows_run(r.root)],
                allow_install=allow_install,
            )
        manifest_extra = {
            "device": "windows-local",
            "isolation": config.platform.windows.isolation,
            "app_id": app_id,  # ham --app-id: replay aynı hedefi bununla bulur
        }
        target_app_id = app_id
        app_id = config_app
    if app_id is None:
        raise AssertionError("app_id must be set by the selected platform")
    write_run_manifest(run_dir, config, artifact, platform, master_seed, manifest_extra)
    save_suppressions(run_dir, rules)
    try:
        return _orchestrate(
            driver,
            config,
            ctx,
            run_dir,
            artifact,
            platform,
            app_id,
            strategy_name,
            fail_on,
            metrics,
            wants_capture,
            scope,
            formats,
            target_app_id=target_app_id if platform is Platform.WINDOWS else None,
        )
    finally:
        if isinstance(driver, RpcDriverClient):
            driver.close()
        if emulator is not None and emulator.owned:
            if note := death_note(emulator, config.platform.android.emulator_gpu):
                typer.echo(f"uyarı: {note}", err=True)
            typer.echo(f"emülatör kapatılıyor ({emulator.serial}, araç başlatmıştı)", err=True)
            kill(AdbClient(_adb_path()).for_serial(emulator.serial), emulator)


def _orchestrate(
    driver: BaseDriver,
    config: RunConfig,
    ctx: RunContext,
    run_dir: RunDir,
    artifact: Path,
    platform: Platform,
    app_id: str,
    strategy_name: str | None,
    fail_on: FailOn,
    metrics: Metrics,
    wants_capture: bool = False,
    scope: ScopeConfig | None = None,
    formats: tuple[str, ...] = ("json", "html"),
    target_app_id: str | None = None,
) -> int:
    built: list[Report] = []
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
    payloads = load_run_payloads(config)
    static_runner = None
    components = component_setup(config) if platform is Platform.ANDROID else None
    if platform is Platform.ANDROID and config.static.enabled:

        def static_runner() -> StaticResult:
            with metrics.measure(f"static_{config.static.depth}"):
                return AndroidApkAnalyzer().analyze(artifact, StaticContext(config.static))

    elif platform is Platform.IOS and config.static.enabled:

        def static_runner() -> StaticResult:
            with metrics.measure("static_ios"):
                return IosStaticAnalyzer().analyze(artifact, StaticContext(config.static))

    elif platform is Platform.WINDOWS and config.static.enabled:
        # ADR 0045 §2: taşınabilir klasör ya da .exe'nin klasörü (yanındaki DLL'ler ve paket dosyalarıyla).
        windows_analyzer = load_windows_analyzer()
        if windows_analyzer is None:
            typer.echo(f"uyarı: statik analiz atlandı; {WINDOWS_STATIC_DEPS}", err=True)
        else:
            program = artifact
            if artifact.suffix.lower() == ".lnk" and isinstance(driver, WindowsDriver) and driver.target_exe:
                program = driver.target_exe
            windows_target = (
                program.parent if program.is_file() and program.suffix.lower() == ".exe" else program
            )

            def static_runner() -> StaticResult:
                with metrics.measure("static_windows"):
                    return windows_analyzer.analyze(windows_target, StaticContext(config.static))

    hosts = first_party_hosts(config) if wants_capture else ()
    if wants_capture:
        run_info["first_party_hosts"] = list(hosts)
    emulator = (
        wants_capture and driver.device_info().is_emulator
    )  # günlük açılmadan önce: cihaz sorgusu sürer
    metrics.instrument(driver)
    began = ctx.clock.now()
    with EventWriter(run_dir.events_path, ctx.clock) as writer:
        capture = (
            build_capture(
                config, run_dir, app_id, emulator, ctx.master_seed, app_only=platform is Platform.WINDOWS
            )
            if wants_capture
            else None
        )
        if capture is not None:
            metrics.proxy_pid = lambda: capture.pid
        tester = (
            build_tester(
                config,
                scope,
                ctx.clock,
                capture.flows_path,
                run_dir.network_dir,
                sessions=capture.sessions,
                emulator=emulator,
                skip_host=lambda host: orchestrator.net_monitor.outside_app(host),
            )
            if capture is not None and scope is not None
            else None
        )

        def report_hook() -> None:
            with metrics.measure("report"):
                built.append(_report(run_dir, orchestrator, formats, fail_on))

        orchestrator = Orchestrator(
            driver=driver,
            oracles=default_oracles(wants_capture, hosts),
            strategy=STRATEGIES.get(chosen)(driver.capabilities(), config.explore),
            ctx=ctx,
            writer=writer,
            config=config,
            severity=severity,
            target=TargetSpec(
                artifact_path=artifact,
                platform=platform,
                app_id=target_app_id
                if platform is Platform.WINDOWS
                else app_id,  # Windows: ham --app-id (None olabilir)
            ),
            report_hook=report_hook,
            run_info=run_info,
            scratch_dir=run_dir.scratch_dir,
            payloads=payloads,
            evidence_root=run_dir.root,
            static=static_runner,
            components=components,
            surface=surface_setup(config, run_dir) if platform is Platform.WINDOWS else None,
            capture=capture,
            authz=tester,
        )
        with _sigint(orchestrator):
            result = orchestrator.run()

    if result.reason == "budget_exhausted" and tester is None:  # yetkilendirme testi süreye eklenir
        metrics.add("overhead", ctx.clock.now() - began - config.run.duration_s)
    measured = metrics.summary(run_dir.events_path)
    run_dir.update_manifest(measured)
    report = built[0] if built else None
    _print_summary(result, run_dir, report)
    for line in measured["over_budget"] if platform is not Platform.FAKE else ():
        typer.echo(f"  yavaş: {line}")
    if result.preflight_blocked:
        return int(ExitCode.PREFLIGHT_BLOCKED)
    if result.reason == "interrupted":
        return int(ExitCode.INTERRUPTED)
    if result.reason == "error":
        return int(ExitCode.TOOL_ERROR)
    findings = report.findings if report is not None else result.findings
    if over_threshold(findings, fail_on):
        return int(ExitCode.FINDINGS)
    # Cihaz koptuysa bulgu çıkmaması "temiz" demek değildir (dördüncü kör tur, Boop: 3 eylemde koptu).
    return int(ExitCode.TOOL_ERROR if result.reason == "driver_unresponsive" else ExitCode.OK)


def _adb_path() -> Path:
    tools = find_sdk_tools()
    if tools.adb is None:
        raise ConfigError("adb bulunamadı: `aegis doctor --platform android` ile ayrıntı alın")
    return tools.adb


def _android_device(config: RunConfig, run_dir: RunDir) -> tuple[AdbClient, EmulatorHandle | None]:
    """Hedef cihazı seçer; cihaz yoksa ve AVD verildiyse emülatörü başlatıp açılışını bekler.

    Seçilemezse seri None kalır: sürücünün preflight'ı ipucuyla engeller (`aegis devices`)."""
    # Bağımlılıklar bu sarmalayıcı üzerinden geçirilir; eski CLI testleri aynı sınırı taklit eder.
    return select_device(
        config,
        run_dir.root,
        tools=find_sdk_tools(),
        adb_factory=AdbClient,
        find_running_fn=find_running,
        start_avd_fn=start_avd,
        wait_boot_fn=wait_boot,
        kill_fn=kill,
    )


def _windows_artifact(artifact: Path, launch: str, remote: bool) -> Path:
    """(W11) `launch: shell` ile App Paths'teki program adı da verilebilir; ad tam yola çevrilir."""
    if launch == "shell" and not remote and not artifact.exists():
        return find_app_path(str(artifact))
    allowed = {".exe", ".lnk", ".msi", ".msix", ".msixbundle", ".appx", ".appxbundle"}
    if not artifact.exists() or (not artifact.is_dir() and artifact.suffix.lower() not in allowed):
        raise ConfigError("--artifact: Windows için .exe, .lnk, kurucu dosyası ya da uygulama klasörü verin")
    if remote and artifact.suffix.lower() == ".lnk":
        raise ConfigError("Kısayol uzak ajanda kullanılamaz; .exe ya da uygulama klasörü verin")
    return artifact


def _windows_driver(
    config: RunConfig,
    clock: Clock,
    run_dir: RunDir,
    launch_plan: LaunchPlan,
    allow_unisolated: bool,
    allow_clear_data: bool,
    unrestored: Sequence[Path] = (),
    allow_install: bool = False,
) -> BaseDriver:
    return WindowsDriver(
        config,
        clock,
        run_dir.root,
        allow_unisolated=allow_unisolated,
        allow_clear_data=allow_clear_data,
        allow_install=allow_install,
        target_exe=launch_plan.exe,
        launch_plan=launch_plan,
        unrestored_runs=unrestored,
    )


def _remote_driver(
    endpoint: str,
    token_file: Path | None,
    clock: Clock,
    share_dir: Path | None,
    config: RunConfig,
    master_seed: int,
    run_dir: RunDir,
    artifact: Path,
) -> RpcDriverClient:
    """`--driver-endpoint`: ajana bağlanır, el sıkışır ve koşunun ayarlarını gönderir (ADR 0040)."""
    if token_file is None:
        raise ConfigError("--driver-endpoint ile --token-file gereklidir")
    host, sep, port = endpoint.rpartition(":")
    if not sep or not host or not port.isdigit():
        raise ConfigError("--driver-endpoint host:port biçiminde olmalı")
    try:
        token = token_file.read_text(encoding="utf-8").strip()
        remote = RpcDriverClient(host, int(port), token, clock=clock, share_dir=share_dir)
        remote.connect()
    except OSError as exc:
        raise ConfigError(f"RPC ajanına bağlanılamadı: {exc}") from exc
    try:
        remote.configure(config, master_seed, run_dir.run_id, artifact)
    except BaseException:
        remote.close()
        raise
    return remote


def _android_driver(
    adb: AdbClient,
    config: RunConfig,
    ctx: RunContext,
    run_dir: RunDir,
    meta: ApkMeta,
    unrestored: list[Path],
) -> AndroidDriver:
    return AndroidDriver(
        adb,
        config,
        ctx.clock,
        ctx.rng("system_dialogs"),
        run_dir.guard_path,
        run_dir.run_id,
        apk_meta=meta,
        unrestored_runs=unrestored,
    )


def _report(
    run_dir: RunDir,
    orchestrator: Orchestrator,
    formats: tuple[str, ...] = ("json", "html"),
    fail_on: FailOn = FailOn.HIGH,
) -> Report:
    # Keşif haritası raporla birlikte yazılır (rapor kapsam bölümü olaylardan türetilir).
    run_dir.screen_graph_path.write_text(
        json.dumps(orchestrator.graph.to_json(), ensure_ascii=False, indent=1), encoding="utf-8"
    )
    if orchestrator.hints is not None:
        write_hints(run_dir, orchestrator.hints)
    # Yazıcı her satırdan sonra flush eder; rapor aynı süreçte dosyadan güvenle okunur.
    built = build_report(run_dir)
    # report.json her zaman yazılır: `aegis diff` ve konsoldaki yol onu kullanır.
    write_reports(built, run_dir, ("json", *formats), fail_on.severity)
    return built


def over_threshold(findings: Sequence[Finding], fail_on: FailOn) -> bool:
    if fail_on.severity is None:
        return False
    limit = SEVERITY_ORDER.index(fail_on.severity)
    return any(SEVERITY_ORDER.index(f.severity) <= limit for f in findings)


def write_run_manifest(
    run_dir: RunDir,
    config: RunConfig,
    artifact: Path,
    platform: Platform,
    seed: int,
    extra: dict[str, Any] | None = None,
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
            **(extra or {}),
        }
    )


def _print_summary(result: RunResult, run_dir: RunDir, report: Report | None) -> None:
    findings = report.findings if report is not None else result.findings
    typer.echo(
        f"koşu bitti ({result.reason}): {result.actions} aksiyon, {len(findings)} bulgu, "
        f"seed {result.master_seed}"
    )
    for finding in findings:
        typer.echo(
            f"  [{finding.severity.value}] {finding.finding_id} {finding.rule_id} ×{finding.occurrences}"
            f" — {finding.title}"
        )
    if report is not None:
        print_suppressed(report)
    for line in static_lines(result.static):
        typer.echo(line)
    for line in component_lines(result.components):
        typer.echo(line)
    for line in _stress_lines(result.stress):
        typer.echo(line)
    for line in network_lines(result.network):
        typer.echo(line)
    if result.error:
        typer.echo(f"motor hatası: {result.error}", err=True)
    if result.report_written:
        typer.echo(f"rapor: {run_dir.report_json_path}")


def network_lines(summary: dict[str, Any] | None) -> list[str]:
    if not summary:
        return []
    lines = [
        f"ağ: {summary.get('flows', 0)} akış, {summary.get('endpoints', 0)} uç nokta; "
        f"HTTPS yakalama: {summary['https_status']}"
    ]
    if summary["rejected_hosts"]:
        lines.append(f"  CA'ya güvenmeyen bağlantılar: {', '.join(summary['rejected_hosts'])}")
    return lines


def component_lines(summary: dict[str, Any] | None) -> list[str]:
    if not summary or "elapsed_s" not in summary:
        return []
    line = (
        f"  bileşen: {len(summary['targets'])} hedef, "
        f"{summary['cases_run']}/{summary['cases_planned']} vaka, "
        f"{sum(summary['crashes'].values())} çökme ({summary['elapsed_s']}/{summary['budget_s']} sn)"
    )
    if summary["errors"]:
        line += f"; sonuçsuz: {sum(summary['errors'].values())}"
    return [line]


def write_hints(run_dir: RunDir, hints: DynamicHints) -> Path:
    """(A11) `static/hints.json`: COMPONENTS fazının (A12) ve kullanıcının okuyacağı ipuçları."""
    run_dir.static_dir.mkdir(parents=True, exist_ok=True)
    path = run_dir.static_dir / "hints.json"
    path.write_text(hints.model_dump_json(indent=1) + "\n", encoding="utf-8")
    return path


WINDOWS_STATIC_DEPS = (
    "Windows statik analizi için: uv sync --extra windows (pefile, dnfile, olefile, asn1crypto)"
)
_WINDOWS_STATIC_MODULES = frozenset({"pefile", "dnfile", "olefile", "asn1crypto"})


def load_windows_analyzer() -> StaticAnalyzer | None:
    """ADR 0045: biçim kütüphaneleri `--extra windows` ile gelir. Yoksa None döner; `aegis` yine açılır
    (Android kullanıcısı bu paketleri kurmak zorunda değildir)."""
    try:
        from aegis.static.windows.analyzer import WindowsStaticAnalyzer
    except ModuleNotFoundError as exc:
        if (exc.name or "").split(".")[0] in _WINDOWS_STATIC_MODULES:
            return None
        raise
    return WindowsStaticAnalyzer()


def static_lines(summary: dict[str, Any] | None) -> list[str]:
    """STATIC fazı özeti (cp1254'te yazılabilir karakterler)."""
    if not summary:
        return []
    lines = [
        f"statik ({summary.get('depth')}{'' if summary.get('complete') else ', KISMİ'}): "
        f"{summary.get('findings', 0)} aday, {summary.get('exported_components', 0)} dışa açık bileşen, "
        f"{len(summary.get('deep_link_patterns') or [])} deep link deseni, "
        f"{len(summary.get('candidate_hosts') or [])} host"
    ]
    lines += [f"  sınırlama: {note}" for note in summary.get("limitations") or []]
    return lines


def _stress_lines(stress: dict[str, Any] | None) -> list[str]:
    """Gerçekleşen stres zamanlamaları (TDD-1 §9: hedef değil, ölçülen). Yalnızca Windows konsol kod
    sayfasında (cp1254) da yazılabilen karakterler: borulanmış çıktı UTF-8 olmayabilir."""
    if not stress:
        return []
    runs = ", ".join(f"{k} {v}" for k, v in stress.get("scenarios", {}).items())
    lines = [f"stres: {runs}"]
    rapid = stress.get("rapid_tap") or {}
    if rapid.get("intervals"):
        lines.append(
            f"  rapid tap aralığı: ort {rapid['mean_interval_ms']} ms, p95 {rapid['p95_interval_ms']} ms, "
            f"maks {rapid['max_interval_ms']} ms (hedef {'/'.join(map(str, rapid['target_interval_ms']))} ms)"
        )
    rotate = stress.get("tap_rotate") or {}
    if rotate:
        lines.append(
            f"  dokunuştan döndürmeye: {rotate['min_ms']}-{rotate['max_ms']} ms, ort {rotate['mean_ms']} ms "
            f"(hedef {rotate['target_ms'][0]}-{rotate['target_ms'][1]} ms)"
        )
    death = stress.get("process_death") or {}
    if death:
        methods = ", ".join(f"{k} {v}" for k, v in death["restore_methods"].items())
        lines.append(
            f"  süreç ölümü: {death['runs']} deneme, {death['killed']} öldürme, "
            f"{death['restored']} geri yükleme ({methods})"
        )
    return lines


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
