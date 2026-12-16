"""`aegis doctor` — ortam tanısı, yarım kalmış koşunun cihaz ayarlarını geri yükleme (TDD-1 §18.3)."""

from __future__ import annotations

import importlib.util
import shutil
import sys
from pathlib import Path
from typing import Annotated

import typer

from aegis.core.config import RunConfig, load_config
from aegis.core.errors import ConfigError, ExitCode
from aegis.core.models import NetworkMode, Platform, PreflightCheck
from aegis.core.rundir import RunDir, find_unfinished_runs
from aegis.drivers.android.adb import AdbClient
from aegis.drivers.android.device_state import DeviceStateGuard, unrestored_guard
from aegis.drivers.android.diagnostics import collect, diagnose
from aegis.drivers.android.sdk import find_sdk_tools
from aegis.drivers.windows.environment import detect as detect_windows_environment
from aegis.network.proxy_manager import network_available, port_is_free, udp_port_is_free

MIN_FREE_GB = 5
_MARK = {True: "  ok ", False: "HATA "}


def doctor(
    platform: Annotated[
        Platform, typer.Option("--platform", "-p", help="Denetlenecek platform.")
    ] = Platform.ANDROID,
    device: Annotated[str | None, typer.Option("--device", help="Cihaz seri numarası.")] = None,
    restore: Annotated[
        Path | None,
        typer.Option("--restore", help="Koşu dizininin guard'ındaki cihaz ayarlarını geri yükle."),
    ] = None,
    check_clean: Annotated[
        Path | None, typer.Option("--check-clean", help="Koşu dizininin cihaz ayarları özgün değerinde mi?")
    ] = None,
    reports: Annotated[
        Path, typer.Option("--reports", help="Yarım kalmış koşuların aranacağı dizin.")
    ] = Path("reports"),
    no_accel: Annotated[bool, typer.Option("--no-accel", help="Hızlandırma kontrolünü atla.")] = False,
    config_file: Annotated[Path | None, typer.Option("--config", "-c", help="Yapılandırma dosyası.")] = None,
) -> None:
    """Ortamı denetler; blocker varsa çıkış kodu 4."""
    if restore is not None:
        raise typer.Exit(_restore(restore))
    if check_clean is not None:
        raise typer.Exit(_check_clean(check_clean))
    if sys.platform == "win32":
        _windows_section()
    if platform is not Platform.ANDROID:
        typer.echo(f"{platform.value} platformu için ortam kontrolü yok.")
        raise typer.Exit(0)
    unrestored = [r.root for r in find_unfinished_runs(reports) if unrestored_guard(r.guard_path)]
    checks = diagnose(collect(serial=device, check_accel=not no_accel, unrestored_runs=unrestored))
    try:
        config = load_config(config_file=config_file)
    except ConfigError as exc:
        typer.echo(f"hata: {exc}", err=True)
        raise typer.Exit(int(ExitCode.CONFIG_ERROR)) from exc
    raise typer.Exit(
        print_checks(
            [*checks, network_check(), *port_checks(config), disk_check(reports), *llm_check(config)]
        )
    )


def network_check() -> PreflightCheck:
    ok = network_available()
    return PreflightCheck(
        name="network",
        ok=ok,
        severity="info",
        detail="ağ yakalama paketleri (mitmproxy) kurulu" if ok else "ağ yakalama paketleri kurulu değil",
        fix_hint=None if ok else "uv sync --extra network (yalnızca ağ yakalama için gerekir)",
    )


def port_checks(config: RunConfig) -> list[PreflightCheck]:
    port = config.network.port
    free = port_is_free(port)
    checks = [
        PreflightCheck(
            name="proxy_port",
            ok=free,
            severity="info",
            detail=f"{port} boş" if free else f"{port} başka bir programda",
            fix_hint=None if free else "Koşu kendisi boş bir port seçer; sabit port için network.port",
        )
    ]
    if config.network.mode is NetworkMode.WIREGUARD and not udp_port_is_free(config.network.wireguard_port):
        checks.append(
            PreflightCheck(
                name="wireguard_port",
                ok=False,
                severity="blocker",
                detail=f"UDP {config.network.wireguard_port} dolu",
                fix_hint="Portu kullanan programı kapatın ya da network.wireguard_port'u değiştirip "
                "`aegis net wireguard` ile cihaz yapılandırmasını yenileyin",
            )
        )
    return checks


def disk_check(reports: Path) -> PreflightCheck:
    existing = next(p for p in (reports.resolve(), *reports.resolve().parents) if p.exists())
    free_gb = shutil.disk_usage(existing).free / 1024**3
    return PreflightCheck(
        name="disk",
        ok=free_gb >= MIN_FREE_GB,
        severity="warning",
        detail=f"{free_gb:.0f} GB boş ({existing})",
        fix_hint=None
        if free_gb >= MIN_FREE_GB
        else "Eski koşuları silin ya da evidence.max_mb ve network.raw_log_max_mb değerlerini düşürün",
    )


def llm_check(config: RunConfig) -> list[PreflightCheck]:
    if not config.llm.enabled:
        return []
    return [
        PreflightCheck(
            name="llm",
            ok=False,
            severity="info",
            detail="llm.enabled açık ama bu sürümde LLM kullanan bir özellik yok",
            fix_hint="llm.enabled: false yapın; Ollama kurmanız gerekmez",
        )
    ]


def print_checks(checks: list[PreflightCheck]) -> int:
    for check in checks:
        mark = (
            _MARK[check.ok]
            if check.ok or check.severity == "blocker"
            else ("UYARI" if check.severity == "warning" else "bilgi")
        )
        typer.echo(f"[{mark}] {check.name:<16} {check.detail}")
        if not check.ok and check.fix_hint:
            typer.echo(f"        → {check.fix_hint}")
    blocked = any(c.severity == "blocker" and not c.ok for c in checks)
    typer.echo("Sonuç: " + ("ENGEL VAR — yukarıdaki ipuçlarını uygulayın" if blocked else "hazır"))
    return int(ExitCode.PREFLIGHT_BLOCKED) if blocked else int(ExitCode.OK)


def _guard(run_dir: Path) -> DeviceStateGuard | None:
    path = RunDir(run_dir).guard_path
    if not path.is_file():
        typer.echo(f"guard dosyası yok: {path} (bu koşu cihaz ayarı değiştirmemiş)")
        return None
    tools = find_sdk_tools()
    if tools.adb is None:
        typer.echo("adb bulunamadı; `aegis doctor --platform android` ile ayrıntı alın", err=True)
        raise typer.Exit(int(ExitCode.CONFIG_ERROR))
    return DeviceStateGuard.load(AdbClient(tools.adb), path)


def _restore(run_dir: Path) -> int:
    guard = _guard(run_dir)
    if guard is None:
        return int(ExitCode.OK)
    pending = [e for e in guard.data.entries if not e.restored]
    typer.echo(f"{guard.data.serial}: {len(pending)} ayar geri yükleniyor…")
    errors = guard.restore_all()
    for error in errors:
        typer.echo(
            f"  başarısız: #{error.entry.seq} {error.entry.key or error.entry.spec}: {error.error}", err=True
        )
    clean = guard.is_clean()
    typer.echo("cihaz temiz" if clean and not errors else "cihaz TEMİZ DEĞİL")
    return int(ExitCode.OK) if clean and not errors else int(ExitCode.TOOL_ERROR)


def _check_clean(run_dir: Path) -> int:
    guard = _guard(run_dir)
    if guard is None:
        return int(ExitCode.OK)
    clean = guard.is_clean()
    typer.echo("cihaz temiz" if clean else "cihaz TEMİZ DEĞİL: `aegis doctor --restore " + str(run_dir) + "`")
    return int(ExitCode.OK) if clean else int(ExitCode.FINDINGS)


def _uia_available() -> bool:
    """Windows UI Automation için `comtypes` paketinin kurulu olup olmadığını denetler."""
    return importlib.util.find_spec("comtypes") is not None


def _windows_section() -> None:
    """Windows makinesinin bilgileri (ADR 0041); algılama hata verirse doctor yine biter."""
    try:
        environment = detect_windows_environment()
    except Exception as exc:  # ortam bilgisi tanı içindir; doctor'u durdurmamalı
        typer.echo(f"Windows ortamı okunamadı: {type(exc).__name__}: {exc}")
        return
    typer.echo("Windows ortamı")
    typer.echo(f"  sürüm: {environment.version_name} (build {environment.build})")
    typer.echo(f"  sürüm türü: {environment.installation_type}; mimari: {environment.arch}")
    typer.echo(f"  yönetici: {'evet' if environment.is_admin else 'hayır'}")
    typer.echo(
        "  Sandbox: "
        f"{'var' if environment.sandbox_installed else 'yok'}; "
        f"wsb: {'var' if environment.wsb_available else 'yok'}; "
        f"Hyper-V: {'var' if environment.hyperv_installed else 'yok'}"
    )
    typer.echo(f"  Smart App Control: {environment.smart_app_control}")
    typer.echo(f"  oturum: {environment.session}; DPI: {environment.dpi or 'bilinmiyor'}")
    if not _uia_available():
        typer.echo("  uyarı: UIA bağımlılığı (comtypes) kurulu değil; kurulum: uv sync --extra windows")
