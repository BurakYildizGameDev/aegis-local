"""Simülatör `.app` paketi ve hazır WebDriverAgent — ADR 0052 §1, §3."""

from __future__ import annotations

import plistlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from aegis.core.errors import ConfigError
from aegis.core.models import AppInfo

WDA_VERSION = "16.15.3"
WDA_URL = (
    "https://github.com/appium/WebDriverAgent/releases/download/"
    f"v{WDA_VERSION}/WebDriverAgentRunner-Build-Sim-arm64.zip"
)
WDA_SHA256 = "02f22b68338bd9c63b30626bb0c639f9e7d6fb260d3b9e30e72c3eb2dd710e1e"
WDA_HOME = Path.home() / ".aegis" / "wda"


@dataclass(frozen=True)
class SimulatorApp:
    path: Path
    bundle_id: str
    executable: str
    name: str
    version: str | None = None
    build: str | None = None

    @property
    def info(self) -> AppInfo:
        return AppInfo(
            app_id=self.bundle_id,
            version_name=self.version,
            version_code=self.build,
            launcher_entry=None,
            debuggable=True,  # simülatörde her uygulamanın verisi okunabilir
        )


def read_app(path: Path) -> SimulatorApp:
    if path.suffix.lower() == ".ipa":
        raise ConfigError(
            f"{path.name}: IPA gerçek aygıt içindir. Çalıştırmak için uygulamanın simülatör derlemesini "
            "(.app klasörü) verin; IPA'yı çalıştırmadan incelemek için `aegis static` kullanın"
        )
    if not path.is_dir() or path.suffix.lower() != ".app":
        raise ConfigError(f"{path}: --platform ios için simülatör derlemesi (.app klasörü) verin")
    info = _plist(path / "Info.plist")
    bundle_id, executable = info.get("CFBundleIdentifier"), info.get("CFBundleExecutable")
    if not isinstance(bundle_id, str) or not isinstance(executable, str):
        raise ConfigError(f"{path.name}: Info.plist içinde CFBundleIdentifier ya da CFBundleExecutable yok")
    platforms = info.get("CFBundleSupportedPlatforms")
    if isinstance(platforms, list) and platforms and "iPhoneSimulator" not in platforms:
        raise ConfigError(
            f"{path.name}: simülatör için derlenmemiş ({', '.join(map(str, platforms))}); Xcode'da hedef "
            "olarak bir simülatör seçip yeniden derleyin"
        )
    return SimulatorApp(
        path=path.resolve(),
        bundle_id=bundle_id,
        executable=executable,
        name=str(info.get("CFBundleDisplayName") or info.get("CFBundleName") or executable),
        version=_optional(info.get("CFBundleShortVersionString")),
        build=_optional(info.get("CFBundleVersion")),
    )


def find_wda(configured: str = "") -> SimulatorApp | None:
    """Hazır WebDriverAgent uygulaması; yoksa None."""
    root = Path(configured).expanduser() if configured else WDA_HOME
    found = [root] if root.suffix == ".app" else sorted(root.glob("**/*Runner.app"))
    for path in found:
        try:
            return read_app(path)
        except ConfigError:
            continue
    return None


def wda_hint() -> str:
    return (
        f"curl -fL -o wda.zip {WDA_URL} && echo '{WDA_SHA256}  wda.zip' | shasum -a 256 -c && "
        f"unzip -q wda.zip -d {WDA_HOME}"
    )


def _plist(path: Path) -> dict[str, Any]:
    try:
        value = plistlib.loads(path.read_bytes())
    except OSError as exc:
        raise ConfigError(f"{path}: okunamadı") from exc
    except Exception as exc:  # plistlib bozuk dosyada türlü istisnalar verir
        raise ConfigError(f"{path}: geçerli bir plist değil") from exc
    return value if isinstance(value, dict) else {}


def _optional(value: Any) -> str | None:
    return None if value is None else str(value)
