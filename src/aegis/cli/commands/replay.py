"""`aegis replay`, `aegis minimize`, `aegis diff` — TDD-1 §17, ADR 0024.

- `replay <koşu> [--until F-xxxx]`: özgün koşunun `run.json`'ından platform, APK, tohum ve yapılandırmayı
  alır; uygulamayı sıfırlayıp (varsayılan `clear_data`) kayıtlı aksiyonları `REPLAY` fazında yeniden
  oynatır. `--attempts N` → N ayrı replay koşusu (her biri kendi dizininde) ve yeniden üretme oranı.
- `minimize <koşu> --finding F-xxxx`: her denemesi bir replay olan ddmin; sonuç özgün koşunun olay
  günlüğüne `finding_minimized` olarak eklenir ve raporu (findings.json + HTML) yeniden üretilir.
- `diff <koşu_a> <koşu_b>`: bulgu parmak izleriyle yeni / kapanan / süren (aynı parmak izi sürümü şart).

Setup flow sırları `run.json`'da maskelidir: flow'da maskeli değer varsa aynı `--config` verilmelidir.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Any

import typer

from aegis.cli.metrics import slower
from aegis.cli.network import build_capture, capture_wanted, first_party_hosts
from aegis.core.clock import Clock, FakeClock, SystemClock
from aegis.core.config import RunConfig, config_sha256, default_config_dir, load_config
from aegis.core.errors import AegisError, ConfigError, ExitCode, PreflightFailed, exit_code_for
from aegis.core.events import EventWriter, append_annotation
from aegis.core.findings import Finding
from aegis.core.fingerprint import FINGERPRINT_VERSION
from aegis.core.models import Platform, PreflightReport, ResetLevel, TargetSpec
from aegis.core.redaction import TOKEN_RE
from aegis.core.report import Report
from aegis.core.rundir import RunDir, create_run_dir
from aegis.core.seeds import RunContext
from aegis.core.severity import load_severity_rules
from aegis.drivers.android.adb import AdbClient
from aegis.drivers.android.emulator import EmulatorHandle, death_note, kill
from aegis.drivers.android.install import ApkMeta, read_apk_meta
from aegis.drivers.base import BaseDriver
from aegis.drivers.fake.app_model import load_app_model
from aegis.drivers.fake.driver import FakeDriver
from aegis.drivers.ios.app import read_app
from aegis.drivers.ios.driver import IosDriver
from aegis.drivers.windows.process import LaunchPlan, resolve_launch
from aegis.engine.minimizer import Minimizer, MinimizeResult
from aegis.engine.orchestrator import Orchestrator, RunResult
from aegis.engine.replay import ReplayMode, ReplayPlan, ReplayScript, load_script, minimization_hints
from aegis.engine.strategies.random_walk import RandomWalk
from aegis.reporting.builder import build_report
from aegis.reporting.html_report import write_html_report
from aegis.reporting.json_report import write_json_report

from .run import (
    _adb_path,
    _android_device,
    _android_driver,
    _report,
    _windows_driver,
    default_oracles,
    load_run_payloads,
    write_run_manifest,
)


def _write_report(run_dir: RunDir, orchestrator: Orchestrator) -> None:
    _report(run_dir, orchestrator)


class ResetChoice(StrEnum):
    CLEAR_DATA = "clear_data"
    REINSTALL = "reinstall"
    SNAPSHOT = "snapshot"
    NONE = "none"


def _reset_level(choice: ResetChoice) -> ResetLevel | None:
    return None if choice is ResetChoice.NONE else ResetLevel(choice.value)


# ------------------------------------------------------------------ ortak oturum
@dataclass
class _Source:
    run: RunDir
    manifest: dict[str, Any]
    platform: Platform
    artifact: Path
    master_seed: int
    config: RunConfig


def _source(run_dir: Path, config_file: Path | None, artifact: Path | None, out: Path | None) -> _Source:
    rd = RunDir(run_dir)
    if not rd.manifest_path.is_file() or not rd.events_path.is_file():
        raise ConfigError(f"{run_dir}: run.json / events.jsonl yok (koşu dizini değil mi?)")
    manifest = json.loads(rd.manifest_path.read_text(encoding="utf-8"))
    platform = Platform(manifest["platform"])
    seed = int(manifest["master_seed"])
    recorded = dict(manifest.get("config") or {})
    mode = (recorded.get("run") or {}).get("mode")
    network = recorded.get("network") or {}
    chaos = network.get("chaos") or {}
    android = (recorded.get("platform") or {}).get("android") or {}
    overrides = {
        "run.master_seed": seed,
        "run.output_dir": str(out) if out else (recorded.get("run") or {}).get("output_dir"),
        # Süre, AVD, proxy ve kaos komut satırından verilmiş olabilir; --config dosyasında görünmez.
        "run.duration_s": (recorded.get("run") or {}).get("duration_s"),
        "platform.android.avd_name": android.get("avd_name"),
        "network.enabled": network.get("enabled"),
        "network.chaos.enabled": chaos.get("enabled"),
        "network.chaos.rules_file": chaos.get("rules_file"),
        "network.offline_mock.file": (network.get("offline_mock") or {}).get("file"),
    }
    if config_file is not None:
        config = load_config(overrides, config_file, mode)
    else:
        flows = json.dumps(recorded.get("setup_flows") or {})
        if TOKEN_RE.search(flows):
            raise ConfigError(
                "setup flow değerleri run.json'da maskeli: özgün koşunun yapılandırmasını --config ile verin "
                "(sırlar ${env:...} ile ortamdan okunur)"
            )
        config = RunConfig.model_validate(recorded)
        config = config.model_copy(
            update={
                "run": config.run.model_copy(
                    update={"master_seed": seed, "output_dir": overrides["run.output_dir"]}
                )
            }
        )
    if config_sha256(config) != manifest.get("config_sha256"):
        typer.echo(
            "uyarı: yapılandırma özgün koşununkinden farklı (config_sha256); replay sapabilir", err=True
        )
    return _Source(
        run=rd,
        manifest=manifest,
        platform=platform,
        artifact=artifact or Path(manifest["artifact"]),
        master_seed=seed,
        config=config,
    )


class _Session:
    """Bir replay/minimize oturumunda cihaz bir kez seçilir; her deneme ayrı koşu dizinine yazılır."""

    def __init__(
        self,
        src: _Source,
        device: str | None,
        allow_unisolated: bool = False,
        allow_clear_data: bool = False,
    ) -> None:
        self.src = src
        self.allow_unisolated, self.allow_clear_data = allow_unisolated, allow_clear_data
        if src.platform is not Platform.WINDOWS and (allow_unisolated or allow_clear_data):
            raise ConfigError(
                "--allow-unisolated ve --allow-clear-data yalnızca Windows koşularında kullanılabilir"
            )
        if src.platform in (Platform.WINDOWS, Platform.IOS) and device:
            raise ConfigError("--device yalnızca Android koşularında kullanılabilir")
        self.config = src.config
        if device:
            android = self.config.platform.android.model_copy(update={"device_serial": device})
            platform = self.config.platform.model_copy(update={"android": android})
            self.config = self.config.model_copy(update={"platform": platform})
        self.base = Path(self.config.run.output_dir)
        self.payloads = load_run_payloads(self.config)
        self.severity = load_severity_rules(default_config_dir() / "severity_rules.yaml")
        # Ağ yakalamalı koşunun tekrarı da yakalamalıdır: hem NET-* bulguları hem uygulamanın gördüğü ağ aynı.
        self.wants_capture = capture_wanted(self.config, src.platform)
        self.first_party = first_party_hosts(self.config) if self.wants_capture else ()
        self._adb: AdbClient | None = None
        self._emulator: EmulatorHandle | None = None
        self.launch_plan: LaunchPlan | None = None
        self.target_app_id: str | None = None  # Windows: ham --app-id (None olabilir)
        self.meta: ApkMeta | None = None
        if src.platform is Platform.FAKE:
            self.app_id = load_app_model(src.artifact).app_id
        elif src.platform is Platform.WINDOWS:
            if not allow_unisolated:
                raise ConfigError(
                    "Windows koşusunu yeniden oynatmak gerçek masaüstüne fare ve klavye girdisi gönderir; "
                    "onaylamak için --allow-unisolated verin"
                )
            recorded = src.manifest.get("app_id")
            self.target_app_id = str(recorded) if recorded else None
            self.launch_plan = resolve_launch(
                src.artifact, self.target_app_id, self.config.platform.windows.launch
            )
            self.app_id = self.launch_plan.app_name
        elif src.platform is Platform.IOS:
            self.app_id = read_app(src.artifact).bundle_id
        else:
            self.meta = read_apk_meta(src.artifact)
            self.app_id = self.meta.package

    def note_script(self, script: ReplayScript) -> None:
        """Kurulacak APK'nın sürümü özgün koşudakinden farklıysa uyarır (TDD-1 §17.1 adım 1)."""
        recorded = script.app.get("version_code")
        if self.meta is not None and recorded is not None and str(recorded) != str(self.meta.version_code):
            typer.echo(
                f"uyarı: APK sürümü özgün koşudakinden farklı ({recorded} -> {self.meta.version_code})",
                err=True,
            )

    def attempt(
        self, plan: ReplayPlan, root: Path | None = None, report: bool = True
    ) -> tuple[RunResult, RunDir]:
        if root is None:
            run_dir = create_run_dir(self.base, self.app_id, datetime.now(UTC))
        else:
            root.mkdir(parents=True)
            (root / "evidence").mkdir()
            run_dir = RunDir(root)
        clock: Clock = FakeClock() if self.src.platform is Platform.FAKE else SystemClock()
        ctx = RunContext(self.src.master_seed, clock)
        driver = self._driver(ctx, run_dir)
        extra = {
            "replay_of": self.src.manifest.get("run_id"),
            "replay_source": str(self.src.run.root),
            "replay_target": plan.script.target.finding_id if plan.script.target else None,
        }
        if self.src.platform is Platform.WINDOWS:
            extra["app_id"] = self.target_app_id
        write_run_manifest(
            run_dir, self.config, self.src.artifact, self.src.platform, self.src.master_seed, extra
        )
        emulator = self.wants_capture and driver.device_info().is_emulator  # günlük açılmadan önce
        with EventWriter(run_dir.events_path, clock) as writer:
            capture = None
            if self.wants_capture:
                capture = build_capture(
                    self.config,
                    run_dir,
                    self.app_id,
                    emulator,
                    self.src.master_seed,
                    plan.script.chaos,
                    app_only=self.src.platform is Platform.WINDOWS,
                )
            orchestrator = Orchestrator(
                driver=driver,
                oracles=default_oracles(self.wants_capture, self.first_party),
                strategy=RandomWalk(driver.capabilities()),  # replay'de kullanılmaz (yabancı ekranda geri)
                ctx=ctx,
                writer=writer,
                config=self.config,
                severity=self.severity,
                target=TargetSpec(
                    artifact_path=self.src.artifact,
                    platform=self.src.platform,
                    app_id=self.target_app_id if self.src.platform is Platform.WINDOWS else self.app_id,
                ),
                report_hook=(lambda: _write_report(run_dir, orchestrator)) if report else None,
                run_info={"artifact": self.src.artifact.as_posix(), **extra},
                scratch_dir=run_dir.scratch_dir,
                payloads=self.payloads,
                evidence_root=run_dir.root,
                replay=plan,
                capture=capture,
            )
            result = orchestrator.run()
        if result.preflight_blocked:  # hiçbir adım oynatılmadı; "yeniden üretilmedi" demek yanlış olur
            raise PreflightFailed(f"replay başlayamadı: {_preflight_blocks(run_dir)}")
        return result, run_dir

    def _driver(self, ctx: RunContext, run_dir: RunDir) -> BaseDriver:
        if self.src.platform is Platform.FAKE:
            return FakeDriver(load_app_model(self.src.artifact), ctx.clock)
        if self.src.platform is Platform.IOS:
            return IosDriver(self.config, ctx.clock, run_dir.root, run_dir.run_id)
        if self.launch_plan is not None:
            return _windows_driver(
                self.config,
                ctx.clock,
                run_dir,
                self.launch_plan,
                self.allow_unisolated,
                self.allow_clear_data,
            )
        assert self.meta is not None
        if self._adb is None:
            self._adb, self._emulator = _android_device(self.config, run_dir)
        return _android_driver(self._adb, self.config, ctx, run_dir, self.meta, [])

    def close(self) -> None:
        if self._emulator is not None and self._emulator.owned:
            if note := death_note(self._emulator, self.config.platform.android.emulator_gpu):
                typer.echo(f"uyarı: {note}", err=True)
            typer.echo(f"emülatör kapatılıyor ({self._emulator.serial}, araç başlatmıştı)", err=True)
            kill(AdbClient(_adb_path()).for_serial(self._emulator.serial), self._emulator)


def _preflight_blocks(run_dir: RunDir) -> str:
    """Koşuyu engelleyen denetimler, ipuçlarıyla."""
    blocks: list[str] = []
    for line in run_dir.events_path.read_text(encoding="utf-8").splitlines():
        data = json.loads(line).get("data") or {}
        if data.get("name") == "preflight":
            report = PreflightReport.model_validate(data["report"])
            blocks += [
                f"{check.detail} ({check.fix_hint})" if check.fix_hint else check.detail
                for check in report.checks
                if check.severity == "blocker" and not check.ok
            ]
    return "; ".join(blocks) or "ön denetim engelledi"


def _guard(body: Callable[[], int]) -> None:
    try:
        code = body()
    except AegisError as exc:
        typer.echo(f"hata: {exc}", err=True)
        raise typer.Exit(exit_code_for(exc)) from exc
    raise typer.Exit(code)


def _reproduced(result: RunResult) -> bool:
    return bool(result.replay and result.replay.get("reproduced"))


def _wider(src: _Source, session: _Session, script: ReplayScript, reset: ResetChoice) -> ReplayScript | None:
    """Bulgunun zinciri son başlatmadan başlar; replay ise uygulama verisini siler. Hata daha önceki bir
    başlatmada kaydedilen ayara ya da dosyaya bağlıysa o adımlar da gerekir (ADR 0103)."""
    if script.target is None or reset is ResetChoice.NONE:
        return None
    wider = load_script(src.run.root, script.target.finding_id, since_wipe=True, payloads=session.payloads)
    return wider if len(wider.steps) > len(script.steps) else None


def _wider_note(script: ReplayScript) -> str:
    return (
        "hata daha önce kaydedilen veriye bağlı olabilir: uygulama verisinin son silinmesinden beri yapılan "
        f"{len(script.steps)} adım oynatılıyor"
    )


# ------------------------------------------------------------------ replay
def replay(
    run_dir: Annotated[Path, typer.Argument(help="Özgün koşu dizini.")],
    until: Annotated[
        str | None, typer.Option("--until", help="Hedef bulgu (F-0003): onun repro zinciri oynatılır.")
    ] = None,
    full: Annotated[bool, typer.Option("--full", help="Koşu başından bulgu anına kadar her şey.")] = False,
    mode: Annotated[ReplayMode, typer.Option("--mode", help="strict: sapmada dur; tolerant: devam.")] = (
        ReplayMode.TOLERANT
    ),
    reset: Annotated[ResetChoice, typer.Option("--reset", help="Başlangıç durumu.")] = ResetChoice.CLEAR_DATA,
    attempts: Annotated[int, typer.Option("--attempts", min=1, help="Kaç kez denensin.")] = 1,
    config_file: Annotated[
        Path | None, typer.Option("--config", "-c", help="Özgün koşunun yapılandırması (sırlar için).")
    ] = None,
    artifact: Annotated[
        Path | None,
        typer.Option("--artifact", "-a", help="Farklı bir APK, Windows uygulaması ya da model ile oynat."),
    ] = None,
    device: Annotated[str | None, typer.Option("--device", help="Android cihaz seri numarası.")] = None,
    out: Annotated[Path | None, typer.Option("--out", "-o", help="Replay koşularının kök dizini.")] = None,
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
) -> None:
    """Bir koşuyu (ya da bir bulgunun zincirini) yeniden oynatır."""

    def body() -> int:
        src = _source(run_dir, config_file, artifact, out)
        session = _Session(src, device, allow_unisolated, allow_clear_data)
        script = load_script(src.run.root, until, full=full, payloads=session.payloads)
        session.note_script(script)
        wider = None if full else _wider(src, session, script, reset)
        if wider is not None and not script.steps:
            script, wider = wider, None  # açılışta görülen bulgu: kendi zinciri boş
            typer.echo(_wider_note(script))

        def play(script: ReplayScript, first: int) -> tuple[int, int]:
            if script.skipped:
                typer.echo(f"uyarı: {len(script.skipped)} aksiyon geri üretilemedi, atlanıyor", err=True)
            plan = ReplayPlan(
                script=script, mode=mode, reset=_reset_level(reset), run_id=src.manifest.get("run_id")
            )
            hits = failed = 0
            for index in range(attempts):
                result, rd = session.attempt(plan)
                info = result.replay or {}
                ok = _reproduced(result)
                hits += ok
                broken = not ok and result.reason == "error"  # ortam hatası: bulgu hakkında bir şey söylemez
                failed += broken
                state = "evet" if ok else ("hayır" if script.target and not broken else "-")
                steps = f"{info.get('performed', 0)}/{info.get('steps', 0)} adım"
                typer.echo(
                    f"deneme {first + index}/{first + attempts - 1}: {result.reason}, "
                    f"yeniden üretildi: {state}, {steps}, {info.get('divergences', 0)} sapma - {rd.root}"
                )
            return hits, failed

        try:
            hits, failed = play(script, 1)
            if wider is not None and not hits and failed < attempts:
                typer.echo(_wider_note(wider))
                hits, failed = play(wider, attempts + 1)
        finally:
            session.close()
        if script.target is None:
            return int(ExitCode.OK)
        note = f" ({failed} deneme hatayla yarım kaldı, sayılmadı)" if failed else ""
        typer.echo(f"{script.target.finding_id}: {hits}/{attempts - failed} denemede yeniden üretildi{note}")
        if failed == attempts:
            return int(ExitCode.TOOL_ERROR)
        return int(ExitCode.OK) if hits else int(ExitCode.FINDINGS)

    _guard(body)


# ------------------------------------------------------------------ minimize
def minimize(
    run_dir: Annotated[Path, typer.Argument(help="Özgün koşu dizini.")],
    finding: Annotated[str, typer.Option("--finding", help="Küçültülecek bulgu (F-0003).")],
    max_attempts: Annotated[int, typer.Option("--max-attempts", min=1, help="En çok replay denemesi.")] = 30,
    time_budget: Annotated[
        float | None, typer.Option("--time-budget", help="Süre bütçesi (sn); yoksa yalnızca deneme sayısı.")
    ] = None,
    mode: Annotated[ReplayMode, typer.Option("--mode")] = ReplayMode.TOLERANT,
    reset: Annotated[ResetChoice, typer.Option("--reset")] = ResetChoice.CLEAR_DATA,
    config_file: Annotated[Path | None, typer.Option("--config", "-c")] = None,
    device: Annotated[str | None, typer.Option("--device")] = None,
    out: Annotated[Path | None, typer.Option("--out", "-o", help="Deneme koşularının kök dizini.")] = None,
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
) -> None:
    """Bir bulgunun repro zincirini delta debugging ile küçültür."""

    def body() -> int:
        src = _source(run_dir, config_file, None, out)
        session = _Session(src, device, allow_unisolated, allow_clear_data)
        script = load_script(src.run.root, finding, payloads=session.payloads)
        session.note_script(script)
        assert script.target is not None
        workdir = create_run_dir(session.base, f"{session.app_id}_minimize", datetime.now(UTC))
        counter = iter(range(1, max_attempts + 2))
        wider = _wider(src, session, script, reset)
        if wider is not None and not script.steps:
            script, wider = wider, None
            typer.echo(_wider_note(script))

        def attempt(source: ReplayScript, subset: tuple[str, ...]) -> bool:
            n = next(counter)
            plan = ReplayPlan(
                script=source.subset(subset),
                mode=mode,
                reset=_reset_level(reset),
                run_id=src.manifest.get("run_id"),
            )
            result, _ = session.attempt(plan, root=workdir.root / f"attempt_{n:02d}", report=False)
            ok = _reproduced(result)
            typer.echo(f"deneme {n}: {len(subset)} adım -> {'üretildi' if ok else 'üretilmedi'}")
            return ok

        clock = FakeClock() if src.platform is Platform.FAKE else SystemClock()
        started = time.monotonic()

        def shorten(source: ReplayScript, attempts: int, seconds: float | None) -> MinimizeResult:
            return Minimizer(
                lambda subset: attempt(source, subset),
                clock,
                max_attempts=attempts,
                time_budget_s=seconds,
                hints=minimization_hints(source),
            ).run(source.action_ids)

        try:
            outcome = shorten(script, max_attempts, time_budget)
            left = max_attempts - outcome.attempts
            seconds = None if time_budget is None else time_budget - outcome.elapsed_s
            if wider is not None and not outcome.reproduced and left > 0 and (seconds is None or seconds > 0):
                typer.echo(_wider_note(wider))
                second = shorten(wider, left, seconds)
                second.attempts += outcome.attempts
                second.log = [*outcome.log, *second.log]
                if second.reproduced:
                    script, outcome = wider, second
                else:
                    outcome.attempts, outcome.log = second.attempts, second.log
        finally:
            session.close()
        _record_minimization(src.run, script, outcome, workdir, time.monotonic() - started)
        shrink = f"{len(outcome.original)} -> {len(outcome.minimal)} adım"
        typer.echo(
            f"{finding}: {shrink} (%{outcome.reduction * 100:.0f} kısalma), {outcome.attempts} deneme"
            f"{'' if outcome.complete else ', bütçe bitti'}"
        )
        return int(ExitCode.OK) if outcome.reproduced else int(ExitCode.FINDINGS)

    _guard(body)


def _record_minimization(
    source: RunDir, script: ReplayScript, outcome: MinimizeResult, workdir: RunDir, wall_s: float
) -> None:
    assert script.target is not None
    data = {
        "finding_id": script.target.finding_id,
        "fingerprint": script.target.fingerprint,
        "reproduced": outcome.reproduced,
        "complete": outcome.complete,
        "attempts": outcome.attempts,
        "original_steps": len(outcome.original),
        "minimal_action_ids": list(outcome.minimal),
        "reduction": round(outcome.reduction, 4),
    }
    (workdir.root / "minimize.json").write_text(
        json.dumps(
            {**data, "source": str(source.root), "wall_s": round(wall_s, 1), "log": outcome.log}, indent=2
        )
        + "\n",
        encoding="utf-8",
    )
    if not outcome.reproduced:
        typer.echo("zincir yeniden üretilemedi: özgün koşu değiştirilmedi", err=True)
        return
    append_annotation(source.events_path, "finding_minimized", data)
    built = build_report(source)
    write_json_report(built, source)
    write_html_report(built, source)
    typer.echo(f"özgün rapor güncellendi: {source.report_json_path}")


# ------------------------------------------------------------------ diff
def diff(
    run_a: Annotated[Path, typer.Argument(help="Önceki koşu (taban).")],
    run_b: Annotated[Path, typer.Argument(help="Sonraki koşu.")],
    json_out: Annotated[Path | None, typer.Option("--json", help="Sonucu JSON dosyasına da yaz.")] = None,
    fail_on_new: Annotated[bool, typer.Option("--fail-on-new", help="Yeni bulgu varsa çıkış 1.")] = False,
) -> None:
    """İki koşunun bulgularını karşılaştırır: yeni / kapanan / süren."""

    def body() -> int:
        a, b = _load_report(run_a), _load_report(run_b)
        if a.fingerprint_version != b.fingerprint_version:
            raise ConfigError(
                f"parmak izi sürümleri farklı ({a.fingerprint_version} != {b.fingerprint_version}): "
                "bulgular karşılaştırılamaz"
            )
        result = compare(a, b)
        for label, key in (
            ("YENİ", "new"),
            ("KAPANAN", "closed"),
            ("SÜREN", "persisting"),
            ("BASTIRILAN", "suppressed"),
        ):
            if key == "suppressed" and not result[key]:
                continue
            rows = result[key]
            typer.echo(f"{label} ({len(rows)})")
            for row in rows:
                typer.echo(
                    f"  [{row['severity']}] {row['rule_id']} {row['fingerprint']}  {_console(row['title'])}"
                )
        if lines := slower(RunDir(run_a).manifest_path, RunDir(run_b).manifest_path):
            typer.echo("YAVAŞLAYAN (donanım farklıysa beklenir)")
            for line in lines:
                typer.echo(f"  {line}")
        if json_out is not None:
            json_out.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            typer.echo(f"yazıldı: {json_out}")
        return int(ExitCode.FINDINGS) if fail_on_new and result["new"] else int(ExitCode.OK)

    _guard(body)


def _load_report(path: Path) -> Report:
    rd = RunDir(path)
    if rd.report_json_path.is_file():
        return Report.model_validate_json(rd.report_json_path.read_text(encoding="utf-8"))
    if rd.events_path.is_file():
        return build_report(rd)
    raise ConfigError(f"{path}: report.json / events.jsonl yok")


def compare(a: Report, b: Report) -> dict[str, Any]:
    """Parmak izine göre: yeni (yalnız B), kapanan (yalnız A; B'de görülmedi), süren (ikisinde).
    Birleştirilmiş bulgunun bütün parmak izleri sayılır (ADR 0027): yalnızca arayüzden görülen bir çökme,
    öbür koşuda deep link bulgusuyla birleşmişse aynı bulgudur."""

    def row(f: Any, other: Any = None) -> dict[str, Any]:
        out = {
            "fingerprint": f.fingerprint,
            "rule_id": f.rule_id,
            "severity": f.severity.value,
            "title": f.title,
            "finding_id": f.finding_id,
        }
        if other is not None:
            out["finding_id_b"] = other.finding_id
        return out

    def prints(f: Finding) -> tuple[str, ...]:
        return (f.fingerprint, *(m.fingerprint for m in f.merged))

    hidden = {s.finding.finding_id for s in b.suppressed}
    # Bastırılan bulgu kaybolmuş değildir: eşleşmeye katılır, ayrı listelenir.
    all_a = [*a.findings, *(s.finding for s in a.suppressed)]
    all_b = [*b.findings, *(s.finding for s in b.suppressed)]
    in_b = {fp: f for f in all_b for fp in prints(f)}
    pairs = [(f, next((in_b[fp] for fp in prints(f) if fp in in_b), None)) for f in all_a]
    matched = {other.finding_id for _, other in pairs if other is not None}
    return {
        "fingerprint_version": a.fingerprint_version or FINGERPRINT_VERSION,
        "run_a": a.run.run_id,
        "run_b": b.run.run_id,
        "new": [row(f) for f in b.findings if f.finding_id not in matched],
        "closed": [row(f) for f, other in pairs if other is None],
        "persisting": [
            row(f, other) for f, other in pairs if other is not None and other.finding_id not in hidden
        ],
        "suppressed": [row(s.finding) for s in b.suppressed],
    }


def _console(text: str) -> str:
    """Windows konsol kod sayfasında (cp1254) yazılamayan karakterler '?' olur (A8: borulanmış çıktı)."""
    return text.encode("cp1254", "replace").decode("cp1254")
