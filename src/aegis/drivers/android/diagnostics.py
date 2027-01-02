"""`aegis doctor --platform android` tanıları — TDD-2 §6.13 preflight tablosu.

`diagnose()` saf bir fonksiyondur (girdi: toplanmış gerçekler); her durum fixture/mock ile test
edilir. `collect()` gerçek ortamdan bu gerçekleri toplar.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from aegis.core.errors import AegisError
from aegis.core.models import DeviceInfo, PreflightCheck
from aegis.drivers.android.adb import AdbClient, DeviceSummary
from aegis.drivers.android.device_info import read_device_info
from aegis.drivers.android.emulator import accel_check, list_avds
from aegis.drivers.android.sdk import SdkTools, find_sdk_tools

MIN_ADB_MAJOR = 34
MIN_API = 30
SUPPORTED_LOCALES = ("en", "tr")
STANDARD_AVDS = ("aegis34", "aegis30")
SETUP_HINT = "Windows: scripts/setup-android-sdk.ps1 · diğer: docs/dev-setup-android.md"


@dataclass(frozen=True)
class DoctorFacts:
    tools: SdkTools
    adb_version: tuple[int, int, int] | None = None
    devices: tuple[DeviceSummary, ...] = ()
    selected_serial: str | None = None
    device: DeviceInfo | None = None
    accel: tuple[bool, str] | None = None
    avds: tuple[str, ...] = ()
    unrestored_runs: tuple[Path, ...] = ()
    errors: tuple[str, ...] = field(default_factory=tuple)
    locale: str | None = None


def _check(
    name: str, ok: bool, severity: Literal["blocker", "warning", "info"], detail: str, hint: str | None = None
) -> PreflightCheck:
    return PreflightCheck(
        name=name,
        ok=ok,
        severity=severity,
        detail=detail,
        fix_hint=None if ok else hint,
    )


def diagnose(facts: DoctorFacts) -> list[PreflightCheck]:
    checks: list[PreflightCheck] = []
    tools = facts.tools
    if tools.adb is None:
        searched = ", ".join(str(p) for p in tools.searched) or "-"
        checks.append(
            _check(
                "adb",
                False,
                "blocker",
                f"adb bulunamadı (aranan: {searched}; PATH)",
                f"Android SDK platform-tools kurun ve ANDROID_HOME ayarlayın. {SETUP_HINT}",
            )
        )
        return checks
    version = facts.adb_version
    version_text = ".".join(map(str, version)) if version else "okunamadı"
    checks.append(
        _check(
            "adb",
            bool(version and version[0] >= MIN_ADB_MAJOR),
            "blocker",
            f"{tools.adb} (platform-tools {version_text})",
            f"platform-tools {MIN_ADB_MAJOR}+ gerekli: `android sdk install platform-tools` "
            'veya sdkmanager "platform-tools"',
        )
    )

    if tools.emulator is None:
        checks.append(
            _check(
                "emulator",
                False,
                "warning",
                "emulator ikilisi bulunamadı",
                f"Yalnızca araç emülatör başlatacaksa gerekli. {SETUP_HINT}",
            )
        )
    elif facts.accel is not None:
        ok, detail = facts.accel
        checks.append(
            _check(
                "acceleration",
                ok,
                "warning",
                detail,
                _accel_hint(detail),
            )
        )
    if tools.emulator is not None:
        missing = [a for a in STANDARD_AVDS if a not in facts.avds]
        checks.append(
            _check(
                "avds",
                not missing,
                "info",
                f"AVD'ler: {', '.join(facts.avds) or 'yok'}",
                f"Eksik standart AVD: {', '.join(missing)}. {SETUP_HINT}",
            )
        )

    checks.extend(_device_checks(facts))
    for run in facts.unrestored_runs:
        checks.append(
            _check(
                "guard",
                False,
                "blocker",
                f"önceki koşunun cihaz ayarları geri yüklenmemiş: {run}",
                f"aegis doctor --restore {run}",
            )
        )
    for error in facts.errors:
        checks.append(_check("probe", False, "warning", error, "Komutu --verbose ile yeniden çalıştırın"))
    return checks


def _accel_hint(detail: str) -> str:
    text = detail.lower()
    if "kvm" in text and "permission" in text:
        return "Kullanıcınızı kvm grubuna ekleyin: sudo usermod -aG kvm $USER (oturumu kapatıp açın)"
    if "kvm" in text:
        return "BIOS/UEFI'de VT-x/AMD-V'yi açın; /dev/kvm yoksa: sudo modprobe kvm_intel (ya da kvm_amd)"
    return "Windows: WHPX (Windows Hypervisor Platform özelliği) · Linux: KVM (/dev/kvm) · macOS: HVF"


def _device_checks(facts: DoctorFacts) -> list[PreflightCheck]:
    online = [d for d in facts.devices if d.online]
    if facts.selected_serial:
        chosen = next((d for d in facts.devices if d.serial == facts.selected_serial), None)
        if chosen is None:
            return [
                _check("device", False, "blocker", f"{facts.selected_serial} bağlı değil", "aegis devices")
            ]
        candidates = [chosen]
    else:
        candidates = online
    problems = [d for d in facts.devices if not d.online]
    hints = {
        "unauthorized": "Cihaz ekranında USB hata ayıklama iznini onaylayın",
        "offline": "adb reconnect (emülatörse yeniden başlatın)",
        "authorizing": "Birkaç saniye bekleyin",
    }
    checks = [
        _check(
            f"device:{d.serial}",
            False,
            "warning",
            f"{d.serial} durumu: {d.state}",
            hints.get(d.state, "adb kill-server && adb start-server"),
        )
        for d in problems
    ]
    if not candidates or (facts.selected_serial and not candidates[0].online):
        checks.append(
            _check(
                "device",
                False,
                "blocker",
                "çevrimiçi cihaz/emülatör yok",
                "emulator -avd aegis34 -no-window (veya aegis run --avd aegis34)",
            )
        )
        return checks
    if len(candidates) > 1:
        serials = ", ".join(d.serial for d in candidates)
        checks.append(
            _check(
                "device", False, "blocker", f"birden çok cihaz bağlı: {serials}", "--device <seri> ile seçin"
            )
        )
        return checks
    checks.append(_check("device", True, "blocker", f"{candidates[0].serial} çevrimiçi"))
    info = facts.device
    if info is not None:
        api_ok = info.api_level is not None and info.api_level >= MIN_API
        checks.append(
            _check(
                "api_level",
                api_ok,
                "warning",
                f"API {info.api_level} ({info.model})",
                f"API {MIN_API}+ desteklenir; birincil imaj API 34 (aegis34)",
            )
        )
        checks.append(
            _check(
                "emulator_device",
                info.is_emulator,
                "info",
                "emülatör" if info.is_emulator else "fiziksel cihaz",
                "Fiziksel cihazlar garanti dışıdır",
            )
        )
    if facts.locale is not None:
        checks.append(
            _check(
                "locale",
                facts.locale.startswith(SUPPORTED_LOCALES),
                "warning",
                f"cihaz dili {facts.locale}",
                "Sistem pencereleri (izin, çökme) yalnızca İngilizce ve Türkçe tanınır: Ayarlar → Diller",
            )
        )
    return checks


def collect(
    *, serial: str | None = None, check_accel: bool = True, unrestored_runs: Sequence[Path] = ()
) -> DoctorFacts:
    tools = find_sdk_tools()
    if tools.adb is None:
        return DoctorFacts(tools=tools, unrestored_runs=tuple(unrestored_runs))
    adb = AdbClient(tools.adb)
    errors: list[str] = []
    version: tuple[int, int, int] | None = None
    devices: tuple[DeviceSummary, ...] = ()
    try:
        version = adb.version()
        devices = tuple(adb.list_devices())
    except AegisError as exc:
        errors.append(f"adb yanıt vermiyor: {exc}")
    online = [d for d in devices if d.online and (serial is None or d.serial == serial)]
    device = locale = None
    if len(online) == 1:
        selected = adb.for_serial(online[0].serial)
        try:
            device = read_device_info(selected)
            locale = (
                selected.getprop("persist.sys.locale") or selected.getprop("ro.product.locale") or "?"
            ).lower()
        except AegisError as exc:
            errors.append(f"cihaz bilgisi okunamadı: {exc}")
    accel = accel_check(tools.emulator) if (tools.emulator and check_accel) else None
    avds = tuple(list_avds(tools.emulator)) if tools.emulator else ()
    return DoctorFacts(
        tools=tools,
        adb_version=version,
        devices=devices,
        selected_serial=serial,
        device=device,
        accel=accel,
        avds=avds,
        unrestored_runs=tuple(unrestored_runs),
        errors=tuple(errors),
        locale=locale,
    )
