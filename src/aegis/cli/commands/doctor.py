"""`aegis doctor` — ortam tanısı, yarım kalmış koşunun cihaz ayarlarını geri yükleme (TDD-1 §18.3)."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

from aegis.core.errors import ExitCode
from aegis.core.models import Platform, PreflightCheck
from aegis.core.rundir import RunDir, find_unfinished_runs
from aegis.drivers.android.adb import AdbClient
from aegis.drivers.android.device_state import DeviceStateGuard, unrestored_guard
from aegis.drivers.android.diagnostics import collect, diagnose
from aegis.drivers.android.sdk import find_sdk_tools
from aegis.network.proxy_manager import network_available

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
) -> None:
    """Ortamı denetler; blocker varsa çıkış kodu 4."""
    if restore is not None:
        raise typer.Exit(_restore(restore))
    if check_clean is not None:
        raise typer.Exit(_check_clean(check_clean))
    if platform is not Platform.ANDROID:
        typer.echo(f"{platform.value} platformu için ortam kontrolü yok.")
        raise typer.Exit(0)
    unrestored = [r.root for r in find_unfinished_runs(reports) if unrestored_guard(r.guard_path)]
    checks = diagnose(collect(serial=device, check_accel=not no_accel, unrestored_runs=unrestored))
    raise typer.Exit(print_checks([*checks, network_check()]))


def network_check() -> PreflightCheck:
    ok = network_available()
    return PreflightCheck(
        name="network",
        ok=ok,
        severity="info",
        detail="ağ yakalama paketleri (mitmproxy) kurulu" if ok else "ağ yakalama paketleri kurulu değil",
        fix_hint=None if ok else "uv sync --extra network (yalnızca ağ yakalama için gerekir)",
    )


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
