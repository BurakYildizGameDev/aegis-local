"""Windows ortam bilgileri; modül Windows dışındaki sistemlerde de içe aktarılabilir."""

from __future__ import annotations

import importlib
import json
import os
import shutil
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from aegis.core.models import ContractModel
from aegis.drivers.windows.win32 import IS_WINDOWS

RegistryReader = Callable[[str, str], object | None]
ProbeMap = Mapping[str, Callable[[], object]]


class WindowsEnvironment(ContractModel):
    build: int
    version_name: str
    edition: str
    installation_type: str
    arch: str
    is_admin: bool
    sandbox_installed: bool
    wsb_available: bool
    hyperv_installed: bool
    smart_app_control: str
    session: str
    dpi: int | None
    screen_locked: bool | None = None
    # (W10) Yol haritası §1.2, §1.7, §1.8; okunamayan bilgi None kalır, uyarı üretmez.
    pending_reboot: bool | None = None
    controlled_folder_access: bool | None = None
    app_control: tuple[str, ...] = ()  # hedefi engelleyebilen kurumsal politika: AppLocker, WDAC
    s_mode: bool = False


def _registry_value(path: str, name: str) -> object | None:
    # Windows'a özgü kod yalnızca IS_WINDOWS dalında çalışır.
    if IS_WINDOWS:
        winreg: Any = importlib.import_module("winreg")

        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path) as key:
                value, _ = winreg.QueryValueEx(key, name)
                return value if isinstance(value, (str, int)) else None
        except OSError:
            return None
    else:
        return None


REBOOT_KEYS = (
    r"SOFTWARE\Microsoft\Windows\CurrentVersion\WindowsUpdate\Auto Update\RebootRequired",
    r"SOFTWARE\Microsoft\Windows\CurrentVersion\Component Based Servicing\RebootPending",
)


def _key_exists(path: str) -> bool:
    winreg: Any = importlib.import_module("winreg")
    try:
        winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path).Close()
    except FileNotFoundError:
        return False
    return True


def _windows_probes() -> dict[str, Callable[[], object]]:
    probes: dict[str, Callable[[], object]] = {}
    if IS_WINDOWS:

        def sandbox_installed() -> object:
            windows_dir = os.environ.get("WINDIR", r"C:\Windows")
            return (Path(windows_dir) / "System32" / "WindowsSandbox.exe").is_file()

        def admin() -> object:
            import ctypes

            windll: Any = getattr(ctypes, "windll")  # noqa: B009
            return bool(windll.shell32.IsUserAnAdmin())

        def session() -> object:
            import ctypes

            windll: Any = getattr(ctypes, "windll")  # noqa: B009
            return "rdp" if windll.user32.GetSystemMetrics(0x1000) else "console"

        def dpi() -> object:
            import ctypes

            windll: Any = getattr(ctypes, "windll")  # noqa: B009
            return int(windll.user32.GetDpiForSystem())

        def native_arch() -> object:
            import ctypes

            process_machine = ctypes.c_ushort()
            native_machine = ctypes.c_ushort()
            windll: Any = getattr(ctypes, "windll")  # noqa: B009
            ok = windll.kernel32.IsWow64Process2(
                windll.kernel32.GetCurrentProcess(),
                ctypes.byref(process_machine),
                ctypes.byref(native_machine),
            )
            if not ok:
                raise OSError("IsWow64Process2 başarısız")
            machine_arch: str = {0x014C: "x86", 0x8664: "x64", 0xAA64: "arm64"}.get(
                native_machine.value, "x86"
            )
            return machine_arch

        def screen_locked() -> bool | None:
            from aegis.drivers.windows.win32 import is_screen_locked

            return is_screen_locked()

        def pending_reboot() -> object:
            return any(_key_exists(path) for path in REBOOT_KEYS)

        def umci() -> object:
            """`SystemCodeIntegrityInformation`: kullanıcı kipi kod bütünlüğü zorlanıyor mu (WDAC, SAC)."""
            import ctypes

            info = (ctypes.c_ulong * 2)(8, 0)
            windll: Any = getattr(ctypes, "windll")  # noqa: B009
            if windll.ntdll.NtQuerySystemInformation(103, info, ctypes.sizeof(info), None):
                raise OSError("NtQuerySystemInformation başarısız")
            enabled, audit = info[1] & 0x04, info[1] & 0x08
            return bool(enabled and not audit)

        probes = {
            "pending_reboot": pending_reboot,
            "umci": umci,
            "is_admin": admin,
            "session": session,
            "dpi": dpi,
            "native_arch": native_arch,
            "sandbox_installed": sandbox_installed,
            "wsb_available": lambda: shutil.which("wsb") is not None,
            "screen_locked": screen_locked,
        }
    return probes


def _version_name(build: int, installation_type: str) -> str:
    if installation_type.lower().startswith("server"):  # "Server", "Server Core"
        if build >= 26100:
            return "Windows Server 2025"
        if build >= 20348:
            return "Windows Server 2022"
        if build >= 17763:
            return "Windows Server 2019"
        return "Windows Server"
    return "Windows 11" if build >= 22000 else "Windows 10"


TESTED, BEST_EFFORT, UNSUPPORTED = "test edildi", "en iyi çabayla", "desteklenmiyor"


def support_level(build: int, installation_type: str, edition: str) -> str:
    """Yol haritası §1.2'deki destek tablosu."""
    if installation_type.lower().startswith("server"):
        return TESTED if build in {20348, 26100} else UNSUPPORTED
    if build in {26200, 26300}:  # 25H2, 26H2
        return TESTED
    if build in {26100, 28000, 19045}:  # 24H2, 26H1, Windows 10 22H2
        return BEST_EFFORT
    if build == 19044 and edition.lower().startswith(("enterprises", "iotenterprises")):  # LTSC 2021
        return BEST_EFFORT
    return UNSUPPORTED if build < 26100 else BEST_EFFORT  # daha yeni sürüm: denenmedi ama engel değil


def warnings(info: WindowsEnvironment) -> list[str]:
    """Koşuyu bozabilecek ortam koşulları, ne yapılacağıyla birlikte (`aegis doctor`)."""
    out: list[str] = []
    if info.s_mode:
        out.append("Windows S modunda: Store dışındaki uygulamalar ve Python çalışmaz")
    elif support_level(info.build, info.installation_type, info.edition) == UNSUPPORTED:
        out.append(f"bu Windows sürümü (build {info.build}) desteklenmiyor; koşu engellenmez ama denenmedi")
    if info.screen_locked:
        out.append("ekran kilitli: koşudan önce kilidi açın, koşu boyunca kilitlenmesin")
    if info.session == "rdp":
        out.append("uzak masaüstü oturumu: pencereyi küçültmeyin ve bağlantıyı kesmeyin, ekran çizilmez")
    if info.pending_reboot:
        out.append("yeniden başlatma bekliyor: uzun koşudan önce bilgisayarı yeniden başlatın")
    if info.smart_app_control == "on":
        out.append("Smart App Control açık: imzasız uygulama engellenir, istisna tanımlanamaz")
    if info.app_control:
        out.append(
            f"{' ve '.join(info.app_control)} politikası etkin: hedef uygulama ya da Python engellenebilir"
        )
    if info.controlled_folder_access:
        out.append(
            "denetimli klasör erişimi açık: hedefin Belgeler gibi klasörlere yazması engellenir ve uygulama "
            "hatası gibi görünebilir"
        )
    return out


def _arch(env: Mapping[str, str], native_arch: object = "x86") -> str:
    native = native_arch if isinstance(native_arch, str) else "x86"
    if native not in {"x64", "arm64", "x86"}:
        native = "x86"
    native_env = env.get("PROCESSOR_ARCHITEW6432", "")
    raw = (native_env or env.get("PROCESSOR_ARCHITECTURE", "")).upper()
    if not raw:
        return native
    if not native_env and raw == "AMD64" and native == "arm64":
        return "arm64"
    detected = {"AMD64": "x64", "ARM64": "arm64", "X86": "x86"}.get(raw)
    return detected if detected is not None else native


def detect(
    *,
    registry: RegistryReader | None = None,
    env: Mapping[str, str] | None = None,
    probes: ProbeMap | None = None,
) -> WindowsEnvironment:
    """Windows bilgilerini toplar; kayıt defteri ve sistem çağrıları testte enjekte edilebilir."""
    if not IS_WINDOWS and (registry is None or probes is None):
        raise RuntimeError("yalnızca Windows (başka sistemde registry ve probes verilmeli)")
    read = registry or _registry_value
    environment = env if env is not None else os.environ
    probe = probes or _windows_probes()
    version_key = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion"
    build_raw = read(version_key, "CurrentBuildNumber")
    build = int(build_raw) if isinstance(build_raw, (str, int)) else 0
    edition_raw = read(version_key, "EditionID")
    edition = edition_raw if isinstance(edition_raw, str) else "unknown"
    install_raw = read(version_key, "InstallationType")
    installation_type = install_raw if isinstance(install_raw, str) else "Client"
    smart_raw = read(r"SYSTEM\CurrentControlSet\Control\CI\Policy", "VerifiedAndReputablePolicyState")
    smart_state = int(smart_raw) if isinstance(smart_raw, (str, int)) else -1
    smart = {0: "off", 1: "on", 2: "evaluation"}.get(smart_state, "unknown")
    hyperv_key = r"SYSTEM\CurrentControlSet\Services\vmms"
    hyperv = read(hyperv_key, "Start") is not None

    def call(name: str, fallback: object) -> object:
        try:
            return probe[name]()
        except Exception:
            return fallback

    arch = _arch(environment, call("native_arch", "x86"))
    dpi_value = call("dpi", None)
    dpi = dpi_value if isinstance(dpi_value, int) else None
    session_value = call("session", "unknown")
    session = (
        session_value if isinstance(session_value, str) and session_value in {"console", "rdp"} else "unknown"
    )
    raw_locked = call("screen_locked", None)
    raw_reboot = call("pending_reboot", None)
    guard = r"Windows Defender\Windows Defender Exploit Guard\Controlled Folder Access"
    cfa = [
        read(rf"SOFTWARE\{root}\{guard}", "EnableControlledFolderAccess")
        for root in (r"Policies\Microsoft", "Microsoft")
    ]
    cfa_state = next((value for value in cfa if value is not None), None)  # politika kullanıcı ayarını ezer
    applocker = read(r"SOFTWARE\Policies\Microsoft\Windows\SrpV2\Exe", "EnforcementMode") == 1
    # Smart App Control da kod bütünlüğü politikasıdır; açıkken WDAC diye ikinci kez bildirilmez.
    wdac = smart in {"off", "unknown"} and call("umci", False) is True
    app_control = tuple(n for n, on in (("AppLocker", applocker), ("WDAC", wdac)) if on)
    return WindowsEnvironment(
        build=build,
        version_name=_version_name(build, installation_type),
        edition=edition,
        installation_type=installation_type,
        arch=arch,
        is_admin=bool(call("is_admin", False)),
        sandbox_installed=bool(call("sandbox_installed", False)),
        wsb_available=bool(call("wsb_available", False)),
        hyperv_installed=hyperv,
        smart_app_control=smart,
        session=session,
        dpi=dpi,
        screen_locked=bool(raw_locked) if isinstance(raw_locked, bool) else None,
        pending_reboot=raw_reboot if isinstance(raw_reboot, bool) else None,
        controlled_folder_access=None if cfa_state is None else cfa_state == 1,
        app_control=app_control,
        s_mode=read(r"SYSTEM\CurrentControlSet\Control\CI\Policy", "SkuPolicyRequired") == 1,
    )


def main() -> None:
    print(json.dumps(detect().model_dump(mode="json"), ensure_ascii=False))


if __name__ == "__main__":
    main()
