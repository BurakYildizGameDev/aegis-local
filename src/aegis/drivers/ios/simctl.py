"""`xcrun simctl` sarmalayıcısı — ADR 0052 §2. Her çağrı zaman sınırlıdır."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from aegis.core.errors import DriverError, DriverTimeout, InstallFailed

DEVICE_PREFIX = "aegis-"  # aracın oluşturduğu simülatörler; doctor kalanları bu adla bulur
_PID = re.compile(r":\s*(\d+)\s*$")

Runner = Callable[[Sequence[str], float, Mapping[str, str] | None], "Output"]


@dataclass(frozen=True)
class Output:
    rc: int
    stdout: str
    stderr: str = ""


@dataclass(frozen=True)
class Simulator:
    udid: str
    name: str
    state: str
    runtime: str = ""


@dataclass(frozen=True)
class DeviceKind:
    name: str
    identifier: str
    runtime: str
    bundle: str


def run_command(argv: Sequence[str], timeout_s: float, env: Mapping[str, str] | None = None) -> Output:
    try:
        done = subprocess.run(
            list(argv),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s,
            env={**os.environ, **env} if env else None,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise DriverTimeout(f"{' '.join(argv[:4])}: {timeout_s:.0f} sn içinde bitmedi") from exc
    except OSError as exc:
        raise DriverError(f"{argv[0]} çalıştırılamadı: {exc}") from exc
    return Output(done.returncode, done.stdout, done.stderr)


def process_alive(pid: int) -> bool:
    """Simülatördeki uygulama Mac'te sıradan bir süreçtir."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True
    return True


def is_macos() -> bool:
    return sys.platform == "darwin"


class Simctl:
    def __init__(self, run: Runner = run_command) -> None:
        self.run = run
        self.udid = ""

    def call(
        self, *args: str, timeout_s: float = 60, check: bool = True, env: Mapping[str, str] | None = None
    ) -> Output:
        out = self.run(["xcrun", "simctl", *args], timeout_s, env)
        if check and out.rc != 0:
            detail = (out.stderr or out.stdout).strip()[-400:]
            raise DriverError(f"simctl {args[0]} başarısız ({out.rc}): {detail}")
        return out

    # ------------------------------------------------------------ simülatörler
    def _json(self, *args: str) -> dict[str, Any]:
        try:
            parsed = json.loads(self.call("list", *args, "-j", timeout_s=120).stdout)
        except ValueError as exc:
            raise DriverError("simctl list çıktısı okunamadı") from exc
        return parsed if isinstance(parsed, dict) else {}

    def devices(self) -> list[Simulator]:
        return [
            Simulator(str(d.get("udid")), str(d.get("name")), str(d.get("state")), runtime)
            for runtime, items in (self._json("devices", "available").get("devices") or {}).items()
            for d in items
        ]

    def pick_iphone(self, wanted: str = "") -> DeviceKind:
        """En yeni iOS çalışma zamanının desteklediği iPhone: `wanted` adlı ya da listedeki ilk."""
        found = [
            r
            for r in self._json("runtimes", "available").get("runtimes") or []
            if r.get("isAvailable") and "SimRuntime.iOS" in str(r.get("identifier"))
        ]
        for runtime in sorted(found, key=lambda r: _version(r.get("version")), reverse=True):
            for kind in runtime.get("supportedDeviceTypes") or []:
                name = str(kind.get("name"))
                if name == wanted or (not wanted and "iPhone" in name):
                    return DeviceKind(
                        name, str(kind["identifier"]), str(runtime["identifier"]), str(kind.get("bundlePath"))
                    )
        raise DriverError(
            f"{wanted or 'iPhone'} simülatörünü açacak iOS çalışma zamanı kurulu değil "
            "(Xcode → Settings → Components)"
        )

    def create(self, name: str, device_type: str, runtime: str) -> str:
        return self.call("create", name, device_type, runtime, timeout_s=120).stdout.strip()

    def boot(self, timeout_s: float) -> None:
        self.call("bootstatus", self.udid, "-b", timeout_s=timeout_s)

    def delete(self, udid: str) -> None:
        self.call("shutdown", udid, timeout_s=60, check=False)  # zaten kapalıysa hata verir
        self.call("delete", udid, timeout_s=60)

    # ------------------------------------------------------------ uygulama
    def install(self, app: Path) -> None:
        out = self.call("install", self.udid, str(app), timeout_s=180, check=False)
        if out.rc != 0:
            raise InstallFailed(
                f"{app.name} simülatöre kurulamadı: {(out.stderr or out.stdout).strip()[-400:]}"
            )

    def uninstall(self, bundle_id: str) -> None:
        self.call("uninstall", self.udid, bundle_id, timeout_s=90)

    def terminate(self, bundle_id: str) -> None:
        self.call("terminate", self.udid, bundle_id, timeout_s=60, check=False)  # çalışmıyorsa hata verir

    def launch(
        self, bundle_id: str, *options: str, env: Mapping[str, str] | None = None, timeout_s: float = 120
    ) -> int:
        child = {f"SIMCTL_CHILD_{k}": v for k, v in (env or {}).items()}
        out = self.call("launch", *options, self.udid, bundle_id, timeout_s=timeout_s, env=child or None)
        match = _PID.search(out.stdout.strip())
        if match is None:
            raise DriverError(f"{bundle_id} başlatıldı ama süreç numarası okunamadı")
        return int(match[1])

    def data_dir(self, bundle_id: str) -> Path:
        return Path(self.call("get_app_container", self.udid, bundle_id, "data").stdout.strip())

    def open_url(self, url: str) -> Output:
        return self.call("openurl", self.udid, url, timeout_s=60, check=False)

    def reset_keychain(self) -> None:
        self.call("keychain", self.udid, "reset", check=False)

    def grant_all(self, bundle_id: str) -> Output:
        return self.call("privacy", self.udid, "grant", "all", bundle_id, check=False)


def _version(value: Any) -> tuple[int, ...]:
    return tuple(int(part) for part in re.findall(r"\d+", str(value or "")))
