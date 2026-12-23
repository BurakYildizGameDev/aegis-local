"""`aegis doctor` — ortam tanısı, yarım kalmış koşunun cihaz ayarlarını geri yükleme (TDD-1 §18.3)."""

from __future__ import annotations

import importlib.util
import shutil
from pathlib import Path
from typing import Annotated

import typer

from aegis.core.config import RunConfig, load_config
from aegis.core.errors import ConfigError, ExitCode, InstallFailed
from aegis.core.models import NetworkMode, Platform, PreflightCheck
from aegis.core.rundir import RunDir, find_unfinished_runs
from aegis.drivers.android.adb import AdbClient
from aegis.drivers.android.device_state import DeviceStateGuard, unrestored_guard
from aegis.drivers.android.diagnostics import collect, diagnose
from aegis.drivers.android.sdk import find_sdk_tools
from aegis.drivers.ios.driver import environment_checks, leftover_simulators
from aegis.drivers.ios.simctl import Simctl, is_macos
from aegis.drivers.windows import win32
from aegis.drivers.windows.environment import detect as detect_windows_environment
from aegis.drivers.windows.environment import support_level
from aegis.drivers.windows.environment import warnings as windows_warnings
from aegis.drivers.windows.installer import uninstall_recorded
from aegis.drivers.windows.package_record import pending_package
from aegis.drivers.windows.wer import WindowsRegistryGuard, unrestored_windows_run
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
    if win32.IS_WINDOWS:
        _windows_section()
    if platform is Platform.WINDOWS:
        pending = (
            [path for path in sorted(reports.iterdir()) if path.is_dir() and unrestored_windows_run(path)]
            if reports.is_dir()
            else []
        )
        for path in pending:
            typer.echo(f"[HATA ] guard            önceki koşudan kalan Windows ayarı ya da paket var: {path}")
            typer.echo(f"        → aegis doctor --restore {path}")
        return_code = int(ExitCode.PREFLIGHT_BLOCKED) if pending else int(ExitCode.OK)
        if not pending:
            typer.echo("Windows ayarları temiz")
        raise typer.Exit(return_code)
    if platform is Platform.IOS:
        raise typer.Exit(_ios(config_file))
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


def _ios(config_file: Path | None) -> int:
    simctl = Simctl()
    checks = environment_checks(simctl, load_config(config_file=config_file).platform.ios.wda_path)
    left = leftover_simulators(simctl) if checks[0].ok and is_macos() else []
    if left:
        checks.append(
            PreflightCheck(
                name="kalan simülatör",
                ok=False,
                severity="warning",
                detail=f"yarıda kalan koşulardan: {', '.join(left)}",
                fix_hint="çalışan koşu yoksa silin: xcrun simctl delete <UDID>",
            )
        )
    return print_checks(checks)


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
    windows_path = RunDir(run_dir).windows_guard_path
    android_path = RunDir(run_dir).guard_path
    package_path = RunDir(run_dir).package_record_path
    if (windows_path.is_file() or package_path.is_file()) and not win32.IS_WINDOWS:
        typer.echo("Windows ayarları yalnızca Windows'ta geri yüklenebilir", err=True)
        return int(ExitCode.CONFIG_ERROR)
    result = int(ExitCode.OK)
    if windows_path.is_file():
        windows_guard = WindowsRegistryGuard.load(windows_path)
        windows_errors = windows_guard.restore_all()
        for windows_error in windows_errors:
            typer.echo(f"  başarısız: {windows_error}", err=True)
        clean = windows_guard.is_clean()
        typer.echo(
            "Windows ayarları temiz" if clean and not windows_errors else "Windows ayarları TEMİZ DEĞİL"
        )
        if not clean or windows_errors:
            result = int(ExitCode.TOOL_ERROR)
    if pending_package(package_path):  # kayıt defterinden sonra: sürücünün kapanış sırası
        try:
            removed = uninstall_recorded(package_path)
        except InstallFailed as exc:
            typer.echo(f"  başarısız: {exc}", err=True)
            result = int(ExitCode.TOOL_ERROR)
        else:
            typer.echo("koşunun kurduğu paket kaldırıldı" if removed else "koşunun paketi makinede yok")
    if not android_path.is_file():
        if not windows_path.is_file() and not package_path.is_file():
            typer.echo(f"guard dosyası yok: {android_path} (bu koşu cihaz ayarı değiştirmemiş)")
        return result
    android_guard = _guard(run_dir)
    if android_guard is None:
        return result
    pending = [e for e in android_guard.data.entries if not e.restored]
    typer.echo(f"{android_guard.data.serial}: {len(pending)} ayar geri yükleniyor…")
    errors = android_guard.restore_all()
    for android_error in errors:
        typer.echo(
            f"  başarısız: #{android_error.entry.seq} "
            f"{android_error.entry.key or android_error.entry.spec}: {android_error.error}",
            err=True,
        )
    clean = android_guard.is_clean()
    typer.echo("cihaz temiz" if clean and not errors else "cihaz TEMİZ DEĞİL")
    android_result = int(ExitCode.OK) if clean and not errors else int(ExitCode.TOOL_ERROR)
    return max(result, android_result)


def _check_clean(run_dir: Path) -> int:
    windows_path = RunDir(run_dir).windows_guard_path
    result = int(ExitCode.OK)
    if windows_path.is_file():
        if not win32.IS_WINDOWS:
            typer.echo("Windows ayarları yalnızca Windows'ta denetlenebilir", err=True)
            return int(ExitCode.CONFIG_ERROR)
        windows_guard = WindowsRegistryGuard.load(windows_path)
        clean = windows_guard.is_clean()
        typer.echo(
            "Windows ayarları temiz"
            if clean
            else "Windows ayarları TEMİZ DEĞİL: `aegis doctor --restore " + str(run_dir) + "`"
        )
        if not clean:
            result = int(ExitCode.FINDINGS)
    if pending_package(RunDir(run_dir).package_record_path):
        typer.echo(f"koşunun kurduğu paket kaldırılmamış: `aegis doctor --restore {run_dir}`")
        result = int(ExitCode.FINDINGS)
    if not RunDir(run_dir).guard_path.is_file():
        return result
    android_guard = _guard(run_dir)
    if android_guard is None:
        return result
    clean = android_guard.is_clean()
    typer.echo("cihaz temiz" if clean else "cihaz TEMİZ DEĞİL: `aegis doctor --restore " + str(run_dir) + "`")
    return max(result, int(ExitCode.OK) if clean else int(ExitCode.FINDINGS))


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
    level = support_level(environment.build, environment.installation_type, environment.edition)
    typer.echo(f"  sürüm: {environment.version_name} (build {environment.build}); destek: {level}")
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
    for warning in windows_warnings(environment):
        typer.echo(f"  uyarı: {warning}")
    if not _uia_available():
        typer.echo("  uyarı: UIA bağımlılığı (comtypes) kurulu değil; kurulum: uv sync --extra windows")
