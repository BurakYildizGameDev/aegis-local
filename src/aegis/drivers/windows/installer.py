"""MSI ve MSIX kurucularını sessizce kurar, koşudan sonra kaldırır (W11, ADR 0049).

Yalnız `--allow-install` onayıyla çağrılır: kurucu keyfî kod çalıştırabilir, makine tek kullanımlık olmalıdır.
Uygulama (ya da başka bir sürümü) zaten kuruluysa kurulmaz: kullanıcının kurulumu değiştirilmez, silinmez.
Sertifika deposuna dokunulmaz; imzasına güvenilmeyen MSIX hatayla biter.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from xml.etree import ElementTree

from aegis.core.errors import ConfigError, InstallFailed
from aegis.drivers.windows import win32
from aegis.drivers.windows.process import RUNTIME_HELPER_EXES, LaunchPlan
from aegis.drivers.windows.win32 import require_windows

INSTALL_TIMEOUT_S = 600.0
MSI_OK = frozenset({0, 3010})  # 3010: kuruldu, yeniden başlatma öneriliyor
MSI_HINTS = {
    1602: "kurulum iptal edildi",
    1603: "kurulum sırasında hata",
    1618: "başka bir kurulum sürüyor",
    1619: "paket açılamadı",
    1625: "sistem ilkesi kurulumu engelliyor",
    1633: "paket bu işlemci mimarisini desteklemiyor",
    1925: "bütün kullanıcılara kurulum yönetici hakkı istiyor",
}
UNTRUSTED = "0x800B0109"
_FOLDER = re.compile(r"Executing op: SetTargetFolder\(Folder=(?P<folder>.*)\)\s*$")
_COPY = re.compile(r"Executing op: FileCopy\(SourceName=.*?,DestName=(?P<name>.*?),Attributes=")


@dataclass(frozen=True)
class InstalledPackage:
    plan: LaunchPlan
    uninstall: Callable[[], None]


def msi_files(log: str) -> list[PureWindowsPath]:
    """Ayrıntılı msiexec günlüğündeki kopyalama işlemlerinden kurulan dosyalar. `InstallLocation` çoğu MSI'da
    boştur, bileşen anahtarı da kayıt defteri değeri olabilir; işlem satırları her dilde aynıdır."""
    folder = ""
    files: list[PureWindowsPath] = []
    for line in log.splitlines():
        if found := _FOLDER.search(line):
            folder = found["folder"]
        elif (found := _COPY.search(line)) and PureWindowsPath(folder).is_absolute():
            files.append(PureWindowsPath(folder) / found["name"])
    return files


def pick_exe(files: list[PureWindowsPath], app_id: str | None) -> PureWindowsPath:
    """Başlatılacak program: `app_id` (ad ya da sondan göreli yol) ya da kurulan tek .exe."""
    programs = [f for f in files if f.suffix.lower() == ".exe" and f.name.lower() not in RUNTIME_HELPER_EXES]
    if app_id:
        wanted = tuple(part.casefold() for part in PureWindowsPath(app_id).parts)
        programs = [f for f in programs if tuple(p.casefold() for p in f.parts[-len(wanted) :]) == wanted]
    if len(programs) != 1:
        names = ", ".join(sorted({f.name for f in files if f.suffix.lower() == ".exe"})) or "yok"
        raise ConfigError(f"Kurulan programlardan biri --app-id ile seçilmeli; adaylar: {names}")
    return programs[0]


def package_identity(path: Path) -> str:
    """MSIX/APPX ya da paket demetinin kimlik adı (kurmadan okunur)."""
    bundle = path.suffix.lower() in {".msixbundle", ".appxbundle"}
    name = "AppxMetadata/AppxBundleManifest.xml" if bundle else "AppxManifest.xml"
    try:
        with zipfile.ZipFile(path) as package, package.open(name) as stream:
            data = stream.read(4 * 1024 * 1024)
        if b"<!DOCTYPE" in data or b"<!ENTITY" in data:  # varlık genişletme saldırısı
            raise InstallFailed("paket manifesti okunamadı")
        root = ElementTree.fromstring(data)
    except (OSError, KeyError, zipfile.BadZipFile, ElementTree.ParseError) as exc:
        raise InstallFailed(f"paket manifesti okunamadı: {path.name}") from exc
    identity = next((e.get("Name") for e in root if e.tag.rsplit("}", 1)[-1] == "Identity"), None)
    if not identity or not re.fullmatch(r"[A-Za-z0-9.-]{3,50}", identity):
        raise InstallFailed(f"paket kimliği okunamadı: {path.name}")
    return identity


def install(artifact: Path, app_id: str | None, log_dir: Path) -> InstalledPackage:
    require_windows("Kurucu yalnızca Windows'ta çalışır")
    log_dir.mkdir(parents=True, exist_ok=True)
    if artifact.suffix.lower() == ".msi":
        return _install_msi(artifact.resolve(), app_id, log_dir)
    return _install_msix(artifact.resolve(), app_id)


# ---------------------------------------------------------------- MSI
def _install_msi(artifact: Path, app_id: str | None, log_dir: Path) -> InstalledPackage:
    product, upgrade = _msi_codes(artifact)
    if _msi_present(product, upgrade):
        raise InstallFailed("uygulama bu makinede zaten kurulu; önce siz kaldırın (araç ona dokunmaz)")
    log = log_dir / "msi-kur.log"
    code = _msiexec("/i", str(artifact), log)
    if code not in MSI_OK:
        hint = MSI_HINTS.get(code, "ayrıntı günlükte")
        raise InstallFailed(f"MSI kurulamadı ({code}: {hint}); günlük: {log}", str(code))

    def uninstall() -> None:
        result = _msiexec("/x", product, log_dir / "msi-kaldir.log")
        if result not in MSI_OK:
            raise InstallFailed(f"MSI kaldırılamadı ({result}): msiexec /x {product}", str(result))

    try:
        # msiexec günlüğü UTF-16 yazar (BOM'lu)
        exe = Path(pick_exe(msi_files(log.read_text(encoding="utf-16", errors="replace")), app_id))
        if not exe.is_file():
            raise InstallFailed(f"kurulan program bulunamadı: {exe}")
    except BaseException:
        uninstall()
        raise
    return InstalledPackage(LaunchPlan("installed", exe, None, exe, None, exe.stem, None), uninstall)


def _msiexec(verb: str, target: str, log: Path) -> int:
    # msiexec kendi komut satırı kuralını kullanır: tırnak yalnız değerin çevresinde olmalı.
    command = f'msiexec.exe {verb} "{target}" /qn /norestart /l*v "{log}"'
    try:
        return subprocess.run(command, timeout=INSTALL_TIMEOUT_S, check=False).returncode
    except subprocess.TimeoutExpired as exc:
        raise InstallFailed(f"msiexec {INSTALL_TIMEOUT_S:.0f} saniyede bitmedi") from exc


def _msi_codes(artifact: Path) -> tuple[str, str]:
    """(ProductCode, UpgradeCode); paket kurulmadan, salt okunur açılır."""
    import ctypes
    from ctypes import wintypes

    msi = win32._windll_type()("msi")
    handle = wintypes.ULONG
    database, view, record = handle(), handle(), handle()
    values = {"ProductCode": "", "UpgradeCode": ""}
    if msi.MsiOpenDatabaseW(str(artifact), None, ctypes.byref(database)):
        raise InstallFailed(f"MSI açılamadı: {artifact.name}")
    try:
        query = "SELECT `Property`, `Value` FROM `Property`"
        if msi.MsiDatabaseOpenViewW(database, query, ctypes.byref(view)) or msi.MsiViewExecute(view, 0):
            raise InstallFailed(f"MSI özellikleri okunamadı: {artifact.name}")
        while msi.MsiViewFetch(view, ctypes.byref(record)) == 0:
            pair = []
            for field in (1, 2):
                buffer = ctypes.create_unicode_buffer(256)
                size = wintypes.DWORD(len(buffer))
                msi.MsiRecordGetStringW(record, field, buffer, ctypes.byref(size))
                pair.append(buffer.value)
            if pair[0] in values:
                values[pair[0]] = pair[1]
            msi.MsiCloseHandle(record)
    finally:
        msi.MsiCloseHandle(view)
        msi.MsiCloseHandle(database)
    if not re.fullmatch(r"\{[0-9A-Fa-f-]{36}\}", values["ProductCode"]):
        raise InstallFailed(f"MSI ürün kodu okunamadı: {artifact.name}")
    return values["ProductCode"], values["UpgradeCode"]


def _msi_present(product: str, upgrade: str) -> bool:
    """Aynı ürün ya da aynı ürün ailesinin başka bir sürümü kurulu mu? Yenisi kurulursa eskisi silinirdi."""
    import ctypes

    msi = win32._windll_type()("msi")
    if msi.MsiQueryProductStateW(product) > 0:  # 1: tanıtılmış, 2: başka kullanıcıda, 5: kurulu
        return True
    buffer = ctypes.create_unicode_buffer(39)
    return bool(upgrade) and msi.MsiEnumRelatedProductsW(upgrade, 0, 0, buffer) == 0


# ---------------------------------------------------------------- MSIX
_QUERY = """
$p = @(Get-AppxPackage -Name $env:AEGIS_PKG)
$list = foreach ($x in $p) {
  $ids = @((Get-AppxPackageManifest $x).Package.Applications.Application | ForEach-Object { $_.Id })
  @{ full = $x.PackageFullName; family = $x.PackageFamilyName; folder = $x.InstallLocation; apps = $ids }
}
ConvertTo-Json -Compress -Depth 4 -InputObject @($list)
"""


def _install_msix(artifact: Path, app_id: str | None) -> InstalledPackage:
    name = package_identity(artifact)
    if _query(name):
        raise InstallFailed("paket bu makinede zaten kurulu; önce siz kaldırın (araç ona dokunmaz)")
    code, output = _powershell(
        "Add-AppxPackage -Path $env:AEGIS_PKG_PATH -ErrorAction Stop", AEGIS_PKG_PATH=str(artifact)
    )
    if code:
        if UNTRUSTED.lower() in output.lower():
            raise InstallFailed(
                "MSIX imzasına güvenilmiyor. Araç sertifika eklemez: test makinesinde imza sertifikasını "
                "Güvenilen Kişiler deposuna (yerel makine) siz ekleyin",
                UNTRUSTED,
            )
        raise InstallFailed(f"MSIX kurulamadı: {output.strip()[:600]}")
    packages = _query(name)
    if not packages:
        raise InstallFailed(f"MSIX kuruldu ama paket bulunamadı: {name}")
    package = packages[0]

    def uninstall() -> None:
        result, text = _powershell(
            "Remove-AppxPackage -Package $env:AEGIS_PKG -ErrorAction Stop", AEGIS_PKG=str(package["full"])
        )
        if result:
            raise InstallFailed(f"MSIX kaldırılamadı ({package['full']}): {text.strip()[:300]}")

    try:
        listed = package["apps"]
        apps = [str(a) for a in listed if a] if isinstance(listed, list) else []
        wanted = app_id.rsplit("!", 1)[-1] if app_id else None
        chosen = [a for a in apps if wanted is None or a.casefold() == wanted.casefold()]
        if len(chosen) != 1:
            names = ", ".join(apps) or "yok"
            raise ConfigError(f"Paketteki uygulamalardan biri --app-id ile seçilmeli; adaylar: {names}")
    except BaseException:
        uninstall()
        raise
    family = str(package["family"])
    plan = LaunchPlan(
        "aumid", Path(str(package["folder"])), None, None, f"{family}!{chosen[0]}", name, family
    )
    return InstalledPackage(plan, uninstall)


def _query(name: str) -> list[dict[str, object]]:
    code, output = _powershell(_QUERY, AEGIS_PKG=name)
    if code:
        raise InstallFailed(f"kurulu paketler okunamadı: {output.strip()[:300]}")
    try:
        found = json.loads(output.strip() or "[]")
    except ValueError as exc:
        raise InstallFailed(f"kurulu paketler okunamadı: {output.strip()[:300]}") from exc
    return [item for item in found if isinstance(item, dict)]


def _powershell(script: str, **values: str) -> tuple[int, str]:
    """Windows PowerShell 5.1 (Appx modülü orada). Değerler betiğe değil ortam değişkenine yazılır: yol ya da
    ad komut olarak yorumlanamaz."""
    prefix = "$ProgressPreference='SilentlyContinue'; [Console]::OutputEncoding=[Text.Encoding]::UTF8; "
    env = {k: v for k, v in os.environ.items() if k.upper() != "PSMODULEPATH"} | values
    command = ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", prefix + script]
    try:
        done = subprocess.run(command, capture_output=True, env=env, timeout=INSTALL_TIMEOUT_S, check=False)
    except subprocess.TimeoutExpired as exc:
        raise InstallFailed(f"PowerShell {INSTALL_TIMEOUT_S:.0f} saniyede bitmedi") from exc
    return done.returncode, (done.stdout + (done.stderr if done.returncode else b"")).decode(
        "utf-8", errors="replace"
    )
