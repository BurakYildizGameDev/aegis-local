"""Emülatör yönetimi — TDD-2 §6.2.

Kural: araç, kullanıcının zaten açık olan emülatörünü KAPATMAZ. Emülatörü araç başlattıysa
`EmulatorHandle.owned = True` olur (run.json'a `emulator_owned` yazılır) ve yalnızca o durumda
`kill()` emülatörü kapatır. `adb emu` komutları `AdbClient` üzerinden gider (süreç olarak adb'yi
yalnızca adb.py çalıştırır).
"""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from aegis.core.clock import Clock, SystemClock
from aegis.core.errors import DeviceUnavailable, DriverError, DriverTimeout
from aegis.drivers.android.adb import AdbClient

FIRST_PORT = 5554
LAST_PORT = 5584  # emülatör konsol portları çift sayılardır
HEADLESS_GPU = "swiftshader_indirect"


@dataclass
class EmulatorHandle:
    avd: str
    serial: str
    owned: bool
    process: subprocess.Popen[bytes] | None = None
    log_path: Path | None = None

    @property
    def port(self) -> int:
        return int(self.serial.rsplit("-", 1)[1])


@dataclass(frozen=True)
class BootStatus:
    online: bool = False
    boot_completed: bool = False
    bootanim_stopped: bool = False
    package_manager: bool = False

    @property
    def ready(self) -> bool:
        return self.online and self.boot_completed and self.bootanim_stopped and self.package_manager


def list_avds(emulator_path: Path) -> list[str]:
    proc = subprocess.run([str(emulator_path), "-list-avds"], capture_output=True, timeout=30, check=False)
    return [line.strip() for line in proc.stdout.decode(errors="replace").splitlines() if _is_avd_line(line)]


def _is_avd_line(line: str) -> bool:
    text = line.strip()
    return bool(text) and not text.startswith(("INFO", "WARNING", "ERROR", "|"))


def accel_check(emulator_path: Path) -> tuple[bool, str]:
    """`emulator -accel-check` → (kullanılabilir mi, açıklama satırı)."""
    try:
        proc = subprocess.run(
            [str(emulator_path), "-accel-check"], capture_output=True, timeout=60, check=False
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, f"accel-check çalıştırılamadı: {exc}"
    text = proc.stdout.decode(errors="replace") + proc.stderr.decode(errors="replace")
    return parse_accel_check(proc.returncode, text)


def parse_accel_check(rc: int, text: str) -> tuple[bool, str]:
    lines = [
        line.strip() for line in text.splitlines() if line.strip() and line.strip() not in {"accel", "accel:"}
    ]
    detail = next((line for line in lines if not line.isdigit()), "çıktı yok")
    return rc == 0 and "usable" in text and "not" not in detail.lower(), detail


def running_avd_name(adb: AdbClient) -> str | None:
    """Bağlı emülatörün AVD adı (`adb emu avd name`); okunamazsa None."""
    command = adb.run("emu", "avd", "name", timeout_s=10, check=False)
    if command.rc != 0:
        return None
    lines = [line.strip() for line in command.stdout.splitlines() if line.strip() and line.strip() != "OK"]
    return lines[0] if lines else None


def find_running(adb: AdbClient, avd: str) -> str | None:
    """Verilen AVD zaten çalışıyorsa seri numarası."""
    for device in adb.list_devices():
        if device.is_emulator and running_avd_name(adb.for_serial(device.serial)) == avd:
            return device.serial
    return None


def free_port(adb: AdbClient) -> int:
    used = {int(d.serial.rsplit("-", 1)[1]) for d in adb.list_devices() if d.is_emulator}
    for port in range(FIRST_PORT, LAST_PORT + 1, 2):
        if port not in used:
            return port
    raise DeviceUnavailable("boş emülatör portu yok (5554–5584 dolu)")


def start_avd(
    emulator_path: Path,
    adb: AdbClient,
    avd: str,
    *,
    headless: bool = True,
    gpu: str | None = None,
    writable_system: bool = False,
    read_only: bool = False,
    log_path: Path | None = None,
) -> EmulatorHandle:
    """AVD zaten açıksa ona bağlanır (owned=False); değilse başlatır (owned=True). Açılışı beklemez."""
    existing = find_running(adb, avd)
    if existing:
        return EmulatorHandle(avd=avd, serial=existing, owned=False)
    port = free_port(adb)
    args = [
        str(emulator_path),
        "-avd",
        avd,
        "-port",
        str(port),
        "-no-boot-anim",
        "-no-snapshot-save",  # kapanışta quickboot kaydı yok: koşu, AVD'nin açılış durumunu kirletmez
        "-netdelay",
        "none",
        "-netspeed",
        "full",
    ]
    if headless:
        args += ["-no-window", "-no-audio"]
        gpu = gpu or HEADLESS_GPU
    if gpu:
        args += ["-gpu", gpu]
    if writable_system:
        args.append("-writable-system")
    if read_only:
        args.append("-read-only")
    stdout = log_path.open("wb") if log_path else subprocess.DEVNULL
    try:
        process = subprocess.Popen(args, stdout=stdout, stderr=subprocess.STDOUT)
    finally:
        if log_path and not isinstance(stdout, int):
            stdout.close()  # alt süreç kendi kopyasını tutar
    return EmulatorHandle(avd=avd, serial=f"emulator-{port}", owned=True, process=process, log_path=log_path)


def boot_status(adb: AdbClient) -> BootStatus:
    state = adb.run("get-state", timeout_s=10, check=False)
    if state.rc != 0 or state.stdout.strip() != "device":
        return BootStatus()
    completed = adb.shell("getprop", "sys.boot_completed", check=False, timeout_s=10).stdout.strip() == "1"
    bootanim = adb.shell("getprop", "init.svc.bootanim", check=False, timeout_s=10).stdout.strip()
    pm = adb.shell("pm", "path", "android", check=False, timeout_s=15)
    return BootStatus(
        online=True,
        boot_completed=completed,
        bootanim_stopped=bootanim in {"stopped", ""},
        package_manager=pm.rc == 0 and pm.stdout.strip().startswith("package:"),
    )


def _log_error(log_path: Path | None) -> str:
    """Emülatör logundaki ilk hata satırı (ör. bulunamayan AVD, eksik sistem kütüphanesi); yoksa boş."""
    try:
        text = log_path.read_text("utf-8", errors="replace") if log_path else ""
    except OSError:
        return ""
    for line in text.splitlines():
        if re.search(r"^(ERROR|FATAL)\b|error while loading shared libraries", line):
            return re.sub(r"^(ERROR|FATAL)\s*\|\s*", "", line.strip())[:300]
    return ""


def wait_boot(
    adb: AdbClient,
    timeout_s: float = 180.0,
    *,
    clock: Clock | None = None,
    poll_s: float = 2.0,
    handle: EmulatorHandle | None = None,
) -> BootStatus:
    """TDD-2 §6.2'nin 4 koşulu sağlanana kadar bekler; olmazsa DriverTimeout."""
    clock = clock or SystemClock()
    deadline = clock.now() + timeout_s
    status = BootStatus()
    while clock.now() < deadline:
        if handle and handle.process and handle.process.poll() is not None:
            hint = f" (log: {handle.log_path})" if handle.log_path else ""
            reason = _log_error(handle.log_path)
            if "Unknown AVD name" in reason:
                raise DeviceUnavailable(
                    f"'{handle.avd}' adlı AVD bulunamadı; kurulu olanları `aegis devices` listeler. AVD'yi "
                    "oluşturduysanız başka klasöre yazılmış olabilir: ANDROID_AVD_HOME ortam değişkenini "
                    f"<ev dizini>/.android/avd yapıp yeniden oluşturun{hint}"
                )
            raise DeviceUnavailable(
                f"emülatör süreci açılırken kapandı, çıkış kodu {handle.process.returncode}"
                + (f": {reason}" if reason else "")
                + hint
            )
        status = boot_status(adb)
        if status.ready:
            return status
        clock.sleep(poll_s)
    raise DriverTimeout(f"emülatör {timeout_s:.0f} sn içinde açılmadı: {status}")


# ---------------------------------------------------------------- snapshot
def snapshot_save(adb: AdbClient, name: str) -> None:
    _emu_ok(adb, "avd", "snapshot", "save", name, timeout_s=120)


def snapshot_load(adb: AdbClient, name: str) -> None:
    _emu_ok(adb, "avd", "snapshot", "load", name, timeout_s=120)


def snapshot_list(adb: AdbClient) -> list[str]:
    return parse_snapshot_list(_emu_ok(adb, "avd", "snapshot", "list", timeout_s=30))


def parse_snapshot_list(text: str) -> list[str]:
    """`adb emu avd snapshot list` çıktısı: başlık + `ID TAG SIZE ...` satırları + `OK`."""
    names: list[str] = []
    for line in text.splitlines():
        parts = line.split()
        if (len(parts) >= 2 and parts[0] == "--") or (len(parts) >= 2 and parts[0].isdigit()):
            names.append(parts[1])
    return names


def _emu_ok(adb: AdbClient, *args: str, timeout_s: float) -> str:
    command = adb.run("emu", *args, timeout_s=timeout_s, check=False)
    text = command.output
    if command.rc != 0 or any(line.strip().startswith("KO") for line in text.splitlines()):
        raise DriverError(f"emu {' '.join(args)} başarısız: {text[-300:]}")
    return text


def death_note(handle: EmulatorHandle, gpu: str | None = None) -> str | None:
    """Aracın başlattığı emülatör kendiliğinden kapandıysa kullanıcıya açıklama; `kill`den önce çağrılır."""
    code = handle.process.poll() if handle.owned and handle.process is not None else None
    if code is None:
        return None
    log = f"; günlük: {handle.log_path}" if handle.log_path else ""
    other = HEADLESS_GPU if gpu == "swangle_indirect" else "swangle_indirect"
    return (
        f"emülatör süreci koşu sırasında kapandı (çıkış kodu {code}{log}). Bazı uygulamalar emülatörün çizim "
        f"yolunu çökertir; `platform.android.emulator_gpu: {other}` ile yeniden deneyin"
    )


def kill(adb: AdbClient, handle: EmulatorHandle, timeout_s: float = 30.0) -> bool:
    """Yalnızca aracın başlattığı emülatörü kapatır; kapattıysa True."""
    if not handle.owned:
        return False
    adb.run("emu", "kill", timeout_s=15, check=False)
    if handle.process is not None:
        try:
            handle.process.wait(timeout=timeout_s)
        except subprocess.TimeoutExpired:
            handle.process.kill()
            handle.process.wait(timeout=10)
    return True


def snapshot_delete(adb: AdbClient, name: str) -> None:
    _emu_ok(adb, "avd", "snapshot", "delete", name, timeout_s=60)
