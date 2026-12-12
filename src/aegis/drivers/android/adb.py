"""Güvenli `adb` komut katmanı — TDD-2 §6.1, altın kural K7.

- Süreçler argüman listesiyle başlatılır; host kabuğu (subprocess kabuk modu) hiç kullanılmaz.
- `shell()` cihaz tarafındaki her argümanı `shlex.quote` ile tırnaklayıp TEK komut satırı yapar:
  `adb shell` argümanları cihazda bir kabuk tarafından yeniden yorumlanır; fuzz payload'ları
  (`'; rm -rf …`, backtick, `$()`) literal kalmalıdır.
- Hatalar sınıflandırılır: cihaz yok/çevrimdışı → `DeviceUnavailable`, zaman aşımı →
  `DriverTimeout`, `INSTALL_FAILED_*` → `InstallFailed(code)`.
- Projede `adb`'yi süreç olarak çalıştıran TEK modül budur (kırmızı çizgi testi denetler).
"""

from __future__ import annotations

import re
import shlex
import subprocess
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from aegis.core.errors import DeviceUnavailable, DriverError, DriverTimeout, InstallFailed

_UNAVAILABLE = re.compile(
    r"device (?:'[^']*' )?(?:offline|not found)|no devices/emulators found|device unauthorized|"
    r"device still (?:authorizing|connecting)|cannot connect to daemon",
    re.IGNORECASE,
)
_INSTALL_FAILED = re.compile(r"\b(INSTALL_(?:FAILED|PARSE_FAILED)_[A-Z0-9_]+)")
_DEVICE_LINE = re.compile(
    r"^(?P<serial>\S+)\s+(?P<state>device|offline|unauthorized|recovery|sideload|bootloader|"
    r"no permissions|authorizing|connecting|host)\b(?P<rest>.*)$"
)
_VERSION = re.compile(r"^Version (?P<major>\d+)\.(?P<minor>\d+)\.(?P<patch>\d+)", re.MULTILINE)


@dataclass(frozen=True)
class CompletedCommand:
    argv: tuple[str, ...]
    rc: int
    stdout: str
    stderr: str
    duration_s: float

    @property
    def output(self) -> str:
        return (self.stdout + self.stderr).strip()


@dataclass(frozen=True)
class DeviceSummary:
    serial: str
    state: str
    properties: dict[str, str] = field(default_factory=dict)  # model, device, product, transport_id

    @property
    def is_emulator(self) -> bool:
        return self.serial.startswith("emulator-")

    @property
    def online(self) -> bool:
        return self.state == "device"


def parse_devices(text: str) -> list[DeviceSummary]:
    """`adb devices -l` çıktısını ayrıştırır (daemon başlatma satırları yok sayılır)."""
    devices: list[DeviceSummary] = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith(("*", "List of devices")):
            continue
        match = _DEVICE_LINE.match(line)
        if not match:
            continue
        props = dict(part.split(":", 1) for part in match.group("rest").split() if ":" in part)
        devices.append(DeviceSummary(match.group("serial"), match.group("state"), props))
    return devices


def parse_adb_version(text: str) -> tuple[int, int, int] | None:
    """`adb version` → platform-tools sürümü, ör. (36, 0, 2)."""
    match = _VERSION.search(text)
    return (int(match["major"]), int(match["minor"]), int(match["patch"])) if match else None


def install_failure_code(text: str) -> str | None:
    match = _INSTALL_FAILED.search(text)
    return match.group(1) if match else None


def classify_error(command: CompletedCommand) -> DriverError:
    """Başarısız komutun çıktısından uygun istisnayı üretir."""
    text = command.output
    code = install_failure_code(text)
    if code:
        return InstallFailed(f"kurulum başarısız: {code}", code=code)
    if _UNAVAILABLE.search(text):
        return DeviceUnavailable(text.splitlines()[-1] if text else "cihaz yok")
    return DriverError(f"adb komutu başarısız (rc={command.rc}): {' '.join(command.argv[1:])}: {text[-500:]}")


def quote_shell(argv: Sequence[str]) -> str:
    """Cihaz kabuğu için tek komut satırı: her argüman ayrı ayrı tırnaklanır."""
    return " ".join(shlex.quote(arg) for arg in argv)


# Salt okunur sorgunun ilk denemesi: normalde 50-200 ms sürer. Emülatörde arada bir tek bir komut takılıyor
# (A12.3'te `pidof`, `settings get` ve `dumpsys input_method` ile görüldü); ikinci deneme hemen dönüyor.
QUERY_FIRST_TIMEOUT_S = 3.0


class AdbClient:
    def __init__(self, adb_path: Path, serial: str | None = None, default_timeout_s: float = 20.0) -> None:
        self.adb_path = adb_path
        self.serial = serial
        self.default_timeout_s = default_timeout_s

    def _base(self) -> list[str]:
        base = [str(self.adb_path)]
        if self.serial:
            base += ["-s", self.serial]
        return base

    def run(self, *args: str, timeout_s: float | None = None, check: bool = True) -> CompletedCommand:
        """`adb [-s serial] <args…>` — argüman listesiyle; host kabuğu kullanılmaz."""
        command = self._execute([*self._base(), *args], timeout_s)
        if check and (command.rc != 0 or _looks_failed(command)):
            raise classify_error(command)
        return command

    def shell(self, *argv: str, timeout_s: float | None = None, check: bool = True) -> CompletedCommand:
        """Cihaz tarafında komut; her argüman `shlex.quote`'lanıp tek komut satırı yapılır."""
        if not argv:
            raise ValueError("shell() en az bir argüman ister")
        return self.run("shell", quote_shell(argv), timeout_s=timeout_s, check=check)

    def query(self, *argv: str, timeout_s: float | None = None, check: bool = True) -> CompletedCommand:
        """Durum değiştirmeyen komut (`getprop`, `pidof`, `dumpsys`…): takılırsa bir kez yinelenir.

        Cihazda bir şey değiştiren komutlar için kullanılmaz: zaman aşımı, komutun çalışmadığı demek değildir.
        """
        first = min(timeout_s or self.default_timeout_s, QUERY_FIRST_TIMEOUT_S)
        try:
            return self.shell(*argv, timeout_s=first, check=check)
        except DriverTimeout:
            return self.shell(*argv, timeout_s=timeout_s, check=check)

    def exec_out(self, *argv: str, timeout_s: float | None = None) -> bytes:
        """Binary çıktı (screencap, run-as cat): satır sonu dönüşümü yok."""
        args = [*self._base(), "exec-out", quote_shell(argv)]
        try:
            proc = subprocess.run(
                args, capture_output=True, timeout=timeout_s or self.default_timeout_s, check=False
            )
        except subprocess.TimeoutExpired as exc:
            raise DriverTimeout(f"adb exec-out zaman aşımı: {' '.join(argv)}") from exc
        if proc.returncode != 0:
            raise classify_error(
                CompletedCommand(tuple(args), proc.returncode, "", _decode(proc.stderr), 0.0)
            )
        return proc.stdout

    def popen_stream(self, *argv: str) -> subprocess.Popen[bytes]:
        """logcat gibi uzun süreli akışlar; çağıran kapatmaktan sorumludur."""
        return subprocess.Popen(
            [*self._base(), "shell", quote_shell(argv)], stdout=subprocess.PIPE, stderr=subprocess.PIPE
        )

    # ---- yardımcılar
    def version(self) -> tuple[int, int, int] | None:
        return parse_adb_version(self._execute([str(self.adb_path), "version"], 10).stdout)

    def list_devices(self) -> list[DeviceSummary]:
        return parse_devices(self._execute([str(self.adb_path), "devices", "-l"], 15).stdout)

    def getprop(self, name: str) -> str:
        return self.query("getprop", name).stdout.strip()

    def wait_for_device(self, timeout_s: float = 30.0) -> None:
        self.run("wait-for-device", timeout_s=timeout_s)

    def reconnect(self, timeout_s: float = 30.0) -> None:
        """`adb reconnect` + `wait-for-device` (TDD-2 §6.1); olmazsa DeviceUnavailable."""
        self.run("reconnect", timeout_s=10, check=False)
        try:
            self.wait_for_device(timeout_s)
        except DriverTimeout as exc:
            raise DeviceUnavailable(
                f"{self.serial or 'cihaz'} {timeout_s:.0f} sn içinde geri gelmedi"
            ) from exc

    def for_serial(self, serial: str) -> AdbClient:
        return AdbClient(self.adb_path, serial, self.default_timeout_s)

    def _execute(self, args: list[str], timeout_s: float | None) -> CompletedCommand:
        timeout = timeout_s or self.default_timeout_s
        started = time.monotonic()
        try:
            proc = subprocess.run(args, capture_output=True, timeout=timeout, check=False)
        except subprocess.TimeoutExpired as exc:
            raise DriverTimeout(f"adb zaman aşımı ({timeout:.0f} sn): {' '.join(args[1:])[:200]}") from exc
        except FileNotFoundError as exc:
            raise DeviceUnavailable(f"adb bulunamadı: {args[0]}") from exc
        return CompletedCommand(
            tuple(args),
            proc.returncode,
            _decode(proc.stdout),
            _decode(proc.stderr),
            time.monotonic() - started,
        )


def _looks_failed(command: CompletedCommand) -> bool:
    # `adb install` bazı sürümlerde başarısızlıkta da 0 döner; "Failure [" ile anlaşılır.
    return "Failure [" in command.stdout or bool(install_failure_code(command.stdout))


def _decode(data: bytes) -> str:
    return data.decode("utf-8", errors="replace").replace("\r\n", "\n")
