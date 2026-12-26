"""Windows hedef süreci hazırlama ve sahiplik yardımcıları."""

from __future__ import annotations

import os
import shutil
import subprocess
import threading
import time
from collections.abc import Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from typing import Literal, Protocol, cast

import psutil

from aegis.core.errors import ConfigError, DriverError, InstallFailed
from aegis.drivers.windows import ntstatus
from aegis.drivers.windows.shortcut import read_shortcut
from aegis.drivers.windows.types import WindowInfo
from aegis.drivers.windows.win32 import IS_WINDOWS, require_windows

# Uygulama olmayan, çalışma zamanının bıraktığı yardımcılar (.NET tek klasör yayını createdump.exe içerir).
# Kendini yeniden başlatan uygulamanın yeni süreci, eskisi bitmeden en çok bu kadar önce açılmıştır.
RESTART_OVERLAP_S = 5.0
EXIT_WATCH_JOIN_S = 3.0
LAUNCH_GRACE_S = 1.0  # başlatıcı devri için süreç bitince bekleme payı
MAX_PORTABLE_COPY_BYTES = 2 * 1024 * 1024 * 1024
RUNTIME_HELPER_EXES = frozenset({"createdump.exe"})
CRASH_KINDS = frozenset({"managed_crash", "native_crash", "abort"})
INSTALLER_SUFFIXES = frozenset({".msi", ".msix", ".msixbundle", ".appx", ".appxbundle"})


@dataclass(frozen=True)
class ProcInfo:
    pid: int
    ppid: int
    exe: str
    name: str
    package_family: str | None = None
    created: float | None = None  # oluşturulma zamanı (epoch sn); pid ile birlikte sürecin kimliği


# Aynı kaynaktan (psutil) okunan oluşturulma zamanları aynıdır; pay yalnız kayan nokta yuvarlaması için.
CREATED_SLACK_S = 0.01


@dataclass(frozen=True)
class LaunchPlan:
    kind: Literal["portable", "installed", "aumid", "installer"]
    source: Path
    exe_relative: str | None
    exe: Path | None
    aumid: str | None
    app_name: str
    package_family: str | None
    args: tuple[str, ...] = ()  # (W11) kısayoldaki argümanlar
    cwd: Path | None = None  # (W11) kısayoldaki çalışma klasörü; yoksa programın klasörü


def resolve_launch(
    artifact: Path, app_id: str | None, launch: str, *, allow_install: bool = False
) -> LaunchPlan:
    """Artefaktı güvenli bir başlatma planına dönüştürür."""
    source = artifact.expanduser().resolve()
    if source.suffix.lower() in INSTALLER_SUFFIXES:
        if not allow_install:
            raise ConfigError(
                "Kurucu çalıştırmak --allow-install ister; yalnız tek kullanımlık bir makinede verin (W-K1)"
            )
        if not source.is_file():
            raise ConfigError(f"Kurucu bulunamadı: {artifact}")
        name = PureWindowsPath(app_id.split("!", 1)[0]).stem if app_id else source.stem
        return LaunchPlan("installer", source, None, None, None, name, None)
    if source.suffix.lower() == ".lnk":
        if app_id:
            raise ConfigError("Kısayol için app_id verilemez")
        link = read_shortcut(source)
        return LaunchPlan("installed", source, None, link.exe, None, link.exe.stem, None, link.args, link.cwd)
    if launch == "aumid" and (app_id is None or "!" not in app_id):
        raise ConfigError("launch: aumid için app_id içinde '!' bulunmalı")
    if app_id is not None and "!" in app_id:
        if launch not in {"auto", "aumid"} or not source.is_dir():
            raise ConfigError("AUMID için paket kurulum klasörü ve launch: aumid gerekir")
        package = app_id.split("!", 1)[0]
        name = package.rsplit("_", 1)[0]
        return LaunchPlan("aumid", source, None, None, app_id, name, package)
    if source.is_dir():
        if app_id:
            requested_exe = Path(app_id)
            candidate = (source / requested_exe).resolve()
            try:
                candidate.relative_to(source)
            except ValueError as exc:
                raise ConfigError("app_id klasör dışına çıkamaz") from exc
            if not candidate.is_file() or candidate.suffix.lower() != ".exe":
                raise ConfigError(f"Klasöre göreli .exe bulunamadı: {app_id}")
        else:
            candidates = sorted(
                (p for p in source.glob("*.exe") if p.name.lower() not in RUNTIME_HELPER_EXES),
                key=lambda p: p.name.lower(),
            )
            if len(candidates) != 1:
                names = ", ".join(p.name for p in candidates) or "yok"
                raise ConfigError(f"Klasörde tek bir üst düzey .exe olmalı; adaylar: {names}")
            candidate = candidates[0]
        exe_relative = candidate.relative_to(source).as_posix()
        return LaunchPlan("portable", source, exe_relative, candidate, None, candidate.stem, None)
    if source.is_file() and source.suffix.lower() == ".exe":
        if app_id:
            raise ConfigError("Kurulu .exe için app_id verilemez")
        return LaunchPlan("installed", source, None, source, None, source.stem, None)
    raise ConfigError(f"Desteklenmeyen artifact: {artifact}")


# Klasör dışındayken hiçbir zaman hedef sayılmayan süreçler: uygulamanın açtığı bağlantı, posta ya da klasör.
FOREIGN_IMAGES = frozenset(
    {
        "msedge.exe",
        "chrome.exe",
        "firefox.exe",
        "iexplore.exe",
        "brave.exe",
        "opera.exe",
        "vivaldi.exe",
        "outlook.exe",
        "olk.exe",
        "thunderbird.exe",
        "explorer.exe",
    }
)


def is_own_process(proc: ProcInfo, app_dir: str | None, package_family: str | None) -> bool:
    """Süreç uygulama klasöründen ya da paketinden mi çalışıyor?"""
    base = PureWindowsPath(app_dir).as_posix().rstrip("/").casefold() if app_dir else None
    exe = PureWindowsPath(proc.exe).as_posix().casefold() if proc.exe else ""
    if base and exe.startswith(base + "/"):
        return True
    return bool(
        package_family and proc.package_family and proc.package_family.casefold() == package_family.casefold()
    )


def target_pids(
    procs: Sequence[ProcInfo],
    *,
    root_pids: set[int],
    app_dir: str | None,
    package_family: str | None,
    root_created: Mapping[int, float] | None = None,
    allow_handoff: bool = True,
) -> set[int]:
    """Kökleri, alt süreçleri ve aynı uygulama klasörü/paketi kullananları bulur.

    Yalnızca `procs` içinde (yaşayan) süreçler döner: çıkmış bir kökün pid'i başka bir sürece verilebilir ve
    araç o yabancı süreci hedef sanmamalı.

    (W9, ADR 0047 §2) Uygulama klasörü ya da paketi dışındaki bir alt süreç yalnız **başlatıcı devrinde**
    hedeftir: kök çıkmış, işi alt sürece bırakmıştır. Kök yaşarken açılan klasör dışı süreç (bağlantıyla
    açılan tarayıcı, `mailto:` ile açılan posta istemcisi, "klasörü aç" ile Explorer) başka bir
    uygulamadır; araç ona dokunmaz. Tarayıcılar klasör dışındaysa hiçbir koşulda hedef değildir.

    (W9b, ADR 0048 §11) Devir, uygulamanın kendi klasöründen bir süreç yaşıyorsa da yoktur. `allow_handoff`
    yanlışsa (uygulama kendi penceresini açmıştı: başlatıcı değil) hiç yoktur: gerçek turda Joplin bir resmi
    Paint'te açıp kapanınca Paint hedef sayılıyordu. Devralan sürecin alt süreçleri yalnız onun klasöründense
    hedeftir (Java ile devralan bir dosya yöneticisinin açtığı düzenleyici değildir).

    (W9) Windows çıkan sürecin pid'ini hızla yeniden verir. Kökün oluşturulma zamanı
    (`root_created`) biliniyorsa o pid'i şimdi taşıyan başka bir süreç kök sayılmaz. Bir alt süreç de
    ebeveyninden sonra oluşmuş olmalıdır; ebeveynin pid'ini şimdi başka bir süreç taşıyorsa, o süreçten
    sonra oluşanlar onun çocuklarıdır. Yoksa yönetici koşucuda `kill()` pid'i devralan bir sistem
    sürecini öldürebilirdi.
    """
    by_pid = {proc.pid: proc for proc in procs}
    alive = set(by_pid)
    recorded = dict(root_created or {})

    def own(proc: ProcInfo) -> bool:
        return is_own_process(proc, app_dir, package_family)

    def impostor(pid: int) -> ProcInfo | None:
        """Kökün pid'ini şimdi taşıyan başka süreç (oluşturulma zamanı kayıtlıdan farklı)."""
        current = by_pid.get(pid)
        expected = recorded.get(pid)
        if current is None or expected is None or current.created is None:
            return None
        return None if abs(current.created - expected) <= CREATED_SLACK_S else current

    impostors = {pid: proc for pid in root_pids if (proc := impostor(pid)) is not None}

    def parent_created(pid: int) -> float | None:
        if pid in recorded:
            return recorded[pid]
        parent = by_pid.get(pid)
        return parent.created if parent is not None else None

    def child_of(proc: ProcInfo, parent: int) -> bool:
        if proc.created is None:
            return True
        born = parent_created(parent)
        if born is not None and proc.created < born - CREATED_SLACK_S:
            return False  # ebeveynden önce oluşmuş: pid'i önceki bir sahibinden kalmış
        other = impostors.get(parent)
        return not (other is not None and other.created is not None and proc.created >= other.created)

    handoff = (
        allow_handoff
        and not ((set(root_pids) & alive) - set(impostors))
        and not any(own(proc) for proc in procs)
    )
    found = set(root_pids)
    heirs: dict[int, str] = {}  # devralan süreç → klasörü
    changed = True
    while changed:
        changed = False
        for proc in procs:
            if proc.ppid not in found or proc.pid in found or not child_of(proc, proc.ppid):
                continue
            folder = PureWindowsPath(proc.exe).parent.as_posix().casefold() if proc.exe else ""
            if own(proc):
                pass
            elif not handoff or proc.name.casefold() in FOREIGN_IMAGES:
                continue
            elif proc.ppid in heirs:
                inherited = heirs[proc.ppid]
                if not inherited or not f"{folder}/".startswith(f"{inherited}/"):
                    continue
                heirs[proc.pid] = inherited
            else:
                heirs[proc.pid] = folder
            found.add(proc.pid)
            changed = True
    found -= {pid for pid, proc in impostors.items() if not own(proc)}
    found.update(proc.pid for proc in procs if own(proc))
    return found & alive


def window_owned(window: WindowInfo, pids: set[int]) -> bool:
    """Pencereyi kendi pid'i veya UWP CoreWindow çocuğu üzerinden tanır."""
    return window.pid in pids or (
        window.class_name == "ApplicationFrameWindow"
        and any(name == "Windows.UI.Core.CoreWindow" and pid in pids for name, pid in window.child_classes)
    )


class _HasWindows(Protocol):
    def pids(self) -> set[int]: ...
    def windows(self) -> list[WindowInfo]: ...


def target_on_screen(window: WindowInfo, proc: _HasWindows) -> bool:
    """(W9b, ADR 0048 §12) Ön plandaki pencere hedefin mi ve hedef ekranda mı?

    Kapatılınca penceresini gizleyip arka planda yaşayan uygulamada (Joplin) gizli pencere ön plan sayılmaya
    devam eder: görünür penceresi kalmayan hedef ekranda değildir. Başka görünür penceresi varsa gizli pencere
    açılmakta olan bir diyalogdur (Notepad++ Yazdır) ve hedef ekranda sayılır."""
    return window_owned(window, proc.pids()) and (window.visible or bool(proc.windows()))


def expand_data_paths(
    templates: Sequence[str],
    app_name: str,
    env: Mapping[str, str],
) -> list[PureWindowsPath]:
    """Güvenli, izin verilen kullanıcı veri dizinlerini genişletir."""
    import re

    if not app_name:
        raise ConfigError("{app} için uygulama adı boş olamaz")
    if ".." in PureWindowsPath(app_name).parts:
        raise ConfigError("Uygulama adı '..' içeremez")
    env_fold = {key.casefold(): value for key, value in env.items()}

    def replace(match: re.Match[str]) -> str:
        key = match.group(1).casefold()
        if key not in env_fold:
            raise ConfigError(f"Bilinmeyen ortam değişkeni: %{match.group(1)}%")
        return env_fold[key]

    allowed_vars = ("appdata", "localappdata", "temp", "programdata", "userprofile")
    roots: list[PureWindowsPath] = []
    for key in allowed_vars:
        if key in env_fold:
            value = PureWindowsPath(env_fold[key])
            if key == "userprofile":
                value = value / "AppData" / "LocalLow"
            roots.append(value)
    results: list[PureWindowsPath] = []
    for template in templates:
        expanded = re.sub(r"%([^%]+)%", replace, template).replace("{app}", app_name)
        path = PureWindowsPath(expanded)
        if expanded.startswith(("\\\\", "//")) or path.drive.startswith("\\\\"):
            raise ConfigError("UNC yolları silinemez")
        if ".." in path.parts:
            raise ConfigError("Veri yolu '..' içeremez")
        if not path.is_absolute():
            raise ConfigError("Veri yolu mutlak olmalı")
        if not path.drive or path == PureWindowsPath(path.drive + "\\"):
            raise ConfigError("Sürücü kökü silinemez")
        forbidden = [
            env_fold[k]
            for k in ("userprofile", "appdata", "localappdata", "temp", "programdata")
            if k in env_fold
        ]
        if any(path == PureWindowsPath(item) for item in forbidden):
            raise ConfigError("Veri kökünün kendisi silinemez")
        if not any(_within(path, root) for root in roots):
            raise ConfigError("Veri yolu izin verilen kullanıcı veri dizinlerinin içinde olmalı")
        results.append(path)
    return results


def _within(path: PureWindowsPath, root: PureWindowsPath) -> bool:
    left, right = path.as_posix().casefold(), root.as_posix().rstrip("/").casefold()
    return left.startswith(right + "/")


# Birleştirilmez, değiştirilir: iki proxy adresi tek değişkende geçersizdir.
REPLACED_ENV = frozenset({"http_proxy", "https_proxy", "all_proxy", "no_proxy"})


def build_launch_env(
    extra_env: Mapping[str, str],
    base_env: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Çocuk süreç ortamını `base_env` (varsayılan `os.environ`) kopyasıyla kurar; ana ortamı değiştirmez.

    Var olan bir değişken boş değilse ek değer boşlukla birleştirilir (aynı değer zaten varsa yinelenmez).
    Proxy değişkenleri değiştirilir; boş değer değişkeni kaldırır.
    """
    merged = dict(os.environ if base_env is None else base_env)
    by_fold = {key.casefold(): key for key in merged}
    for key, value in extra_env.items():
        if key.casefold() in REPLACED_ENV:
            merged.pop(by_fold.pop(key.casefold(), key), None)
        if not value:
            continue
        existing_key = by_fold.get(key.casefold())
        if existing_key is not None:
            existing_val = merged[existing_key].strip()
            if not existing_val:
                merged[existing_key] = value
            elif value not in existing_val.split():
                merged[existing_key] = f"{existing_val} {value}"
        else:
            merged[key] = value
            by_fold[key.casefold()] = key
    return merged


def is_junction(path: Path) -> bool:
    checker = getattr(os.path, "isjunction", None)
    return bool(checker(path)) if checker is not None else False


def _validate_portable_source(source: Path, max_bytes: int | None = None) -> None:
    limit = MAX_PORTABLE_COPY_BYTES if max_bytes is None else max_bytes
    if os.path.islink(source) or is_junction(source):
        raise ConfigError("Taşınabilir uygulama klasörü sembolik bağlantı veya junction olamaz")
    total = 0
    for root, dirs, files in os.walk(source, followlinks=False):
        root_path = Path(root)
        for name in (*dirs, *files):
            entry = root_path / name
            if os.path.islink(entry) or is_junction(entry):
                raise ConfigError(f"Taşınabilir kaynak bağlantı içeremez: {entry.name}")
        for name in files:
            total += os.lstat(root_path / name).st_size
            if total > limit:
                raise ConfigError(f"Taşınabilir uygulama boyutu kopyalama sınırını aşıyor (> {limit} bayt)")


class AppProcess:
    """Uygulama sürecinin Windows'a özgü yaşam döngüsü."""

    def __init__(self, plan: LaunchPlan, work_dir: Path) -> None:
        self.plan = plan
        self.work_dir = work_dir.resolve()
        self._root_pids: set[int] = set()
        self._root_created: dict[int, float] = {}
        self._popen: subprocess.Popen[bytes] | None = None
        # Kendini yeniden başlatan ya da işi başka sürece devreden uygulamanın yaşayan süreci: (pid, tutamaç).
        self._successor: tuple[int, int] | None = None
        # İzlenen süreç temiz bittikten sonra yaşayan, henüz penceresi olmayan süreçler: pid → tutamaç.
        self._windowless: dict[int, int] = {}
        # İlk süreç bittiği anda uyanan izleyici: yeni süreç iki yoklama arasında açılıp çökebilir.
        self._lock = threading.RLock()
        self._exit_watch: threading.Thread | None = None
        self._root_exit: float | None = None  # ilk sürecin bittiği an (epoch sn)
        # (W9b) Bu başlatmada uygulamanın kendi penceresi görüldü mü? Görüldüyse başlatıcı değildir.
        self._own_window_seen = False
        self._outside_pids: set[int] = set()  # son sorguda hedef sayılan klasör dışı süreçler (devir)
        # Oluşturulma zamanı olmadan (eski kural) hedef sayılacak ama artık sayılmayan süreçler: pid → imaj.
        self.identity_excluded: dict[int, str] = {}

    def prepare(self) -> None:
        if self.plan.kind == "portable":
            _validate_portable_source(self.plan.source)
            dest = self.work_dir / "app"
            self.work_dir.mkdir(parents=True, exist_ok=True)
            if dest.exists():
                shutil.rmtree(dest)
            shutil.copytree(self.plan.source, dest)
            self.plan = LaunchPlan(
                self.plan.kind,
                self.plan.source,
                self.plan.exe_relative,
                dest / (self.plan.exe_relative or ""),
                None,
                self.plan.app_name,
                None,
            )

    def preexisting(self) -> list[int]:
        target = str(self.plan.exe.resolve()).casefold() if self.plan.exe else None
        return [
            p.pid
            for p in _processes(self.plan.package_family, self.plan.app_name)
            if (target and p.exe.casefold() == target)
            or (self.plan.package_family and p.package_family == self.plan.package_family)
        ]

    def launch(
        self,
        args: Sequence[str] = (),
        *,
        env: Mapping[str, str] | None = None,
    ) -> int:
        require_windows("Uygulama başlatma yalnızca Windows'ta")
        if self.plan.kind == "aumid":
            import ctypes
            import ctypes.wintypes
            import sys

            if not hasattr(sys, "coinit_flags"):
                setattr(sys, "coinit_flags", 0)  # noqa: B010 — COINIT_MULTITHREADED
            import comtypes
            from comtypes import COMMETHOD, GUID, HRESULT, POINTER, IUnknown

            interface_base = cast(type, IUnknown)
            activation_manager = type(
                "IApplicationActivationManager",
                (interface_base,),
                {
                    "_iid_": GUID("{2E941141-7F97-4756-BA1D-9DECDE894A3D}"),
                    "_methods_": (
                        COMMETHOD(
                            [],
                            HRESULT,
                            "ActivateApplication",
                            (["in"], ctypes.wintypes.LPCWSTR, "appUserModelId"),
                            (["in"], ctypes.wintypes.LPCWSTR, "arguments"),
                            (["in"], ctypes.c_int, "options"),
                            (["out"], POINTER(ctypes.wintypes.DWORD), "processId"),
                        ),
                        COMMETHOD(
                            [],
                            HRESULT,
                            "ActivateForFile",
                            (["in"], ctypes.wintypes.LPCWSTR, "appUserModelId"),
                            (["in"], POINTER(IUnknown), "itemArray"),
                            (["in"], ctypes.wintypes.LPCWSTR, "verb"),
                            (["out"], POINTER(ctypes.wintypes.DWORD), "processId"),
                        ),
                        COMMETHOD(
                            [],
                            HRESULT,
                            "ActivateForProtocol",
                            (["in"], ctypes.wintypes.LPCWSTR, "appUserModelId"),
                            (["in"], POINTER(IUnknown), "itemArray"),
                            (["out"], POINTER(ctypes.wintypes.DWORD), "processId"),
                        ),
                    ),
                },
            )

            co_initialized = False
            manager = None
            try:
                try:
                    comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
                    co_initialized = True
                except OSError as exc:
                    raw_code = getattr(exc, "winerror", None)
                    if raw_code is None:
                        raw_code = getattr(exc, "hresult", 0)
                    if (int(raw_code or 0) & 0xFFFFFFFF) != 0x80010106:
                        raise
                manager = comtypes.CoCreateInstance(
                    GUID("{45BA127D-10A8-46EA-8AB7-56EA9078943C}"),
                    interface=activation_manager,
                    clsctx=comtypes.CLSCTX_LOCAL_SERVER,
                )
                pid_value = manager.ActivateApplication(self.plan.aumid, " ".join(args) or None, 0)
            except Exception as exc:
                hresult = getattr(exc, "hresult", None)
                if hresult is not None:
                    hex_code = f"0x{int(hresult) & 0xFFFFFFFF:08X}"
                    raise InstallFailed(
                        f"Paket uygulaması başlatılamadı (HRESULT {hex_code}): {exc}"
                    ) from exc
                raise InstallFailed(f"Paket uygulaması başlatılamadı: {exc}") from exc
            finally:
                manager = None
                if co_initialized:
                    comtypes.CoUninitialize()
            pid_int = int(pid_value)
            self._set_root(pid_int)
            return pid_int
        if self.plan.exe is None:
            raise DriverError("Başlatılacak exe yok")
        try:
            if env:
                self._popen = subprocess.Popen(
                    [str(self.plan.exe), *self.plan.args, *args],
                    cwd=self.plan.cwd or self.plan.exe.parent,
                    shell=False,
                    env=build_launch_env(env),
                )
            else:
                self._popen = subprocess.Popen(
                    [str(self.plan.exe), *self.plan.args, *args],
                    cwd=self.plan.cwd or self.plan.exe.parent,
                    shell=False,
                )
        except OSError as exc:
            raise InstallFailed(f"Uygulama başlatılamadı: {exc}") from exc
        self._set_root(self._popen.pid)
        self._exit_watch = threading.Thread(target=self._watch_exit, args=(self._popen,), daemon=True)
        self._exit_watch.start()
        return self._popen.pid

    def _set_root(self, pid: int) -> None:
        with self._lock:
            self._drop_successor()
            self._drop_windowless()
            self._exit_watch = None
            self._root_exit = None
        self._root_pids = {pid}
        self._root_created = {}
        self._own_window_seen = False
        self._outside_pids = set()
        with suppress(psutil.Error, OSError):
            self._root_created[pid] = float(psutil.Process(pid).create_time())

    def pids(self) -> set[int]:
        procs = _processes(self.plan.package_family, self.plan.app_name)
        app_dir = str(self.plan.exe.parent) if self.plan.exe else None
        found = target_pids(
            procs,
            root_pids=self._root_pids,
            root_created=self._root_created,
            app_dir=app_dir,
            package_family=self.plan.package_family,
            allow_handoff=not self._own_window_seen,
        )
        self._outside_pids = {
            proc.pid
            for proc in procs
            if proc.pid in found
            and proc.pid not in self._root_pids
            and not is_own_process(proc, app_dir, self.plan.package_family)
        }
        if self._root_created:
            # Kanıt: oluşturulma zamanı olmadan hedef sayılacak süreçler (pid'i devralan, bayat ppid'li).
            # Sürücü bunları `pid_identity_excluded` teknik olayıyla bir kez yazar.
            legacy = target_pids(
                procs,
                root_pids=self._root_pids,
                app_dir=app_dir,
                package_family=self.plan.package_family,
                allow_handoff=not self._own_window_seen,
            )
            names = {proc.pid: proc.name for proc in procs}
            for pid in legacy - found:
                self.identity_excluded.setdefault(pid, names.get(pid, ""))
        self._follow_successor(procs, found)
        return found

    @property
    def successor_pid(self) -> int | None:
        return self._successor[0] if self._successor else None

    def _drop_successor(self) -> None:
        previous, self._successor = self._successor, None
        if previous is not None:
            from aegis.drivers.windows.win32 import close_process

            close_process(previous[1])

    def _drop_windowless(self) -> None:
        handles, self._windowless = list(self._windowless.values()), {}
        if handles:
            from aegis.drivers.windows.win32 import close_process

            for handle in handles:
                close_process(handle)

    def _watch_exit(self, popen: subprocess.Popen[bytes]) -> None:
        """Süreç bitince ondan sonra yaşayan süreçlerin tutamacını hemen alır."""
        code = popen.wait()
        ended = time.time()
        if ntstatus.describe(code).kind in CRASH_KINDS:
            return
        with suppress(psutil.Error, OSError):
            procs = _processes(self.plan.package_family, self.plan.app_name)
            found = target_pids(
                procs,
                root_pids={popen.pid},
                root_created=dict(self._root_created),
                app_dir=str(self.plan.exe.parent) if self.plan.exe else None,
                package_family=self.plan.package_family,
                allow_handoff=not self._own_window_seen,
            )
            with self._lock:
                if self._popen is popen and self._exit_watch is threading.current_thread():
                    self._root_exit = ended
                    self._note_windowless(procs, found)

    def _join_exit_watch(self) -> None:
        """İlk süreç bittiyse izleyicinin işi bitirmesi beklenir; yaşıyorsa beklenmez."""
        if self._exit_watch is not None and self._popen is not None and self._popen.poll() is not None:
            self._exit_watch.join(EXIT_WATCH_JOIN_S)

    def _note_windowless(self, procs: Sequence[ProcInfo], found: set[int]) -> None:
        """Pencere açamadan çökebilecek adaylar. Kendi penceresini göstermiş uygulamada aday, ilk süreç
        biterken açılmış aynı programdır: baştan beri çalışan yardımcılar (Electron) kapanırken çökebilir."""
        from aegis.drivers.windows.win32 import open_process

        exe = _exe_key(str(self.plan.exe)) if self.plan.exe else ""
        for proc in procs:
            if proc.pid not in found or proc.pid in self._windowless or proc.pid == self.successor_pid:
                continue
            if self._own_window_seen:
                old = (
                    self._root_exit is not None
                    and proc.created is not None
                    and proc.created < self._root_exit - RESTART_OVERLAP_S
                )
                if old or _exe_key(proc.exe) != exe:
                    continue
            handle = open_process(proc.pid)
            if handle is not None:
                self._windowless[proc.pid] = handle

    def _follow_successor(self, procs: Sequence[ProcInfo], found: set[int]) -> None:
        """İzlenen süreç çökmeden bitti ama uygulama başka süreçte pencere gösteriyorsa o izlenir.

        Çıkış düğmesinde kendini yeniden başlatan uygulamanın (`Application.Restart`) ilk süreci 0 ile biter;
        izlenmezse sonraki sürecin çökmesi "temiz çıkış" sayılır. İlk süreç çöktüyse kodu korunur: sonradan
        açılan pencere uygulamanın çökme bildirimidir.

        Henüz pencere yoksa adayların tutamacı alınır: pencere açamadan çökerse kodu `exit_code` bulur. Kendi
        penceresini göstermiş uygulamada aday yalnız aynı programdır; yardımcı süreçler sayılmaz."""
        if not IS_WINDOWS or not found or self._popen is None:
            return
        code = self._tracked_exit_code()
        if code is None or ntstatus.describe(code).kind in CRASH_KINDS:
            return
        self._join_exit_watch()
        from aegis.drivers.windows.win32 import enum_top_windows, open_process

        pid = next((w.pid for w in enum_top_windows() if w.pid in found), None)
        if pid is None:
            with self._lock:
                self._note_windowless(procs, found)
            return
        if pid == self.successor_pid:
            return
        handle = open_process(pid)
        if handle is not None:
            with self._lock:
                self._drop_successor()
                self._drop_windowless()
                self._successor = (pid, handle)

    def windows(self) -> list[WindowInfo]:
        require_windows("Pencere sorgusu yalnızca Windows'ta")
        from aegis.drivers.windows.win32 import enum_top_windows

        pids = self.pids()
        found = [w for w in enum_top_windows() if window_owned(w, pids)]
        if any(w.pid not in self._outside_pids for w in found):
            self._own_window_seen = True
        return found

    def wait_window(self, timeout_s: float) -> WindowInfo | None:
        started = time.monotonic()
        deadline = started + max(0.0, timeout_s)
        while time.monotonic() < deadline:
            windows = self.windows()
            if windows:
                return windows[0]
            # Süreç (ve devrettiği alt süreçler) bittiyse beklemenin anlamı yok: açılışta çökme.
            if time.monotonic() - started > LAUNCH_GRACE_S and not self.alive():
                return None
            time.sleep(min(0.1, max(0, deadline - time.monotonic())))
        return None

    def alive(self) -> bool:
        return bool(self.pids())

    def exit_code(self) -> int | None:
        """İzlenen sürecin çıkış kodu; yaşıyorsa None. Devralan süreç varsa onunki.

        İzlenen süreç temiz bittiyse ve ardından gelen süreç pencere açamadan çöktüyse artık o izlenir."""
        code = self._tracked_exit_code()
        if code is None or ntstatus.describe(code).kind in CRASH_KINDS:
            return code
        self._join_exit_watch()
        from aegis.drivers.windows.win32 import process_exit_code

        with self._lock:
            for pid, handle in self._windowless.items():
                later = process_exit_code(handle)
                if later is not None and ntstatus.describe(later).kind in CRASH_KINDS:
                    del self._windowless[pid]
                    self._drop_successor()
                    self._drop_windowless()
                    self._successor = (pid, handle)
                    return later
        return code

    def _tracked_exit_code(self) -> int | None:
        if self._successor is not None:
            from aegis.drivers.windows.win32 import process_exit_code

            return process_exit_code(self._successor[1])
        return self._popen.poll() if self._popen else None

    def kill(self, grace_s: float = 3.0) -> None:
        for pid in self.pids():
            try:
                psutil.Process(pid).terminate()
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        deadline = time.monotonic() + max(0, grace_s)
        while time.monotonic() < deadline and self.pids():
            time.sleep(min(0.1, deadline - time.monotonic()))
        for pid in self.pids():
            with suppress(psutil.NoSuchProcess, psutil.AccessDenied):
                psutil.Process(pid).kill()

    def reinstall(self) -> None:
        if self.plan.kind != "portable":
            raise DriverError("Yalnızca taşınabilir uygulama yeniden kopyalanabilir")
        self.kill()
        self.remove_copy()
        self.prepare()

    def clear_data(self, paths: Sequence[Path]) -> list[Path]:
        removed = []
        for path in paths:
            if path.exists():
                shutil.rmtree(path) if path.is_dir() else path.unlink()
                removed.append(path)
        return removed

    def remove_copy(self) -> None:
        if self.plan.kind != "portable":
            raise DriverError("Yalnızca taşınabilir uygulama kopyası kaldırılabilir")
        dest = (self.work_dir / "app").resolve()
        try:
            dest.relative_to(self.work_dir)
        except ValueError as exc:
            raise DriverError("Kopya çalışma klasörü dışında") from exc
        if dest.exists():
            shutil.rmtree(dest)


def _exe_key(path: str) -> str:
    return PureWindowsPath(path).as_posix().casefold()


def _processes(package_family: str | None = None, app_name: str | None = None) -> list[ProcInfo]:
    del app_name
    result = []
    for proc in psutil.process_iter(["pid", "ppid", "exe", "name", "create_time"]):
        try:
            info = proc.info
            package = None
            pid = int(info["pid"])
            if package_family and IS_WINDOWS and pid > 4:
                from aegis.drivers.windows.win32 import package_family_name

                package = package_family_name(pid)
            result.append(
                ProcInfo(
                    pid,
                    int(info.get("ppid") or 0),
                    str(info.get("exe") or ""),
                    str(info.get("name") or ""),
                    package,
                    _created(info.get("create_time")),
                )
            )
        except (psutil.AccessDenied, psutil.NoSuchProcess, psutil.ZombieProcess):
            continue
    return result


def _created(value: object) -> float | None:
    return float(value) if isinstance(value, int | float) else None
