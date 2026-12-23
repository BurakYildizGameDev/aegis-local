"""Birden çok APK taşıyan paketler (`.apks`, `.xapk`, `.apkm`, `.aab`) → APK klasörü (ADR 0053).

- `.apks`: bundletool çıktısı (`toc.pb` + `splits/`) ya da APK dışa aktaran bir uygulamanın arşivi (kökte).
- `.xapk` (APKPure), `.apkm` (APKMirror): kökte APK'lar. `.xapk` ayrıca OBB dosyası taşıyabilir.
- `.aab`: kurulabilir değildir; bundletool ile evrensel APK'ya çevrilir. bundletool araçla gelmez.

Paket süreç boyunca bir kez açılır; geçici klasör çıkışta silinir. Arşivdeki yollar kullanılmaz: her APK kendi
adıyla tek klasöre yazılır.
"""

from __future__ import annotations

import atexit
import os
import re
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path, PurePosixPath

from aegis.core.errors import ConfigError

BUNDLE = ".aab"
ARCHIVES = (".apks", ".xapk", ".apkm")
PACKAGE_SUFFIXES = (*ARCHIVES, BUNDLE)
BUNDLETOOL_ENV = "AEGIS_BUNDLETOOL"
BUNDLETOOL_HINT = (
    "bundletool gerekli (Java 17 ile): https://github.com/google/bundletool/releases adresinden .jar "
    f"dosyasını indirip yolunu {BUNDLETOOL_ENV} ortam değişkenine yazın ya da `bundletool` komutunu "
    "PATH'e ekleyin"
)
BUNDLETOOL_TIMEOUT_S = 900.0
MAX_APKS = 1000
MAX_TOTAL_BYTES = 8 * 1024**3
OBB_MARKER = "obb-var.txt"
_BASE_NAMES = ("base.apk", "base-master.apk", "universal.apk")
_CONFIG_NAME = re.compile(r"(^|[._-])config[._]|^split_", re.IGNORECASE)
_KEY_ARGS = ("-storepass", "android", "-keypass", "android", "-alias", "androiddebugkey")

_unpacked: dict[tuple[str, int, int], Path] = {}


def is_package(path: Path) -> bool:
    return path.suffix.lower() in PACKAGE_SUFFIXES and path.is_file()


def unpack(path: Path) -> Path:
    """Paketi APK klasörüne açar; tek APK ve klasör olduğu gibi döner."""
    if not is_package(path):
        return path
    stat = path.stat()
    key = (str(path.resolve()), stat.st_size, stat.st_mtime_ns)
    folder = _unpacked.get(key)
    if folder is not None and folder.is_dir():
        return folder
    folder = Path(tempfile.mkdtemp(prefix="aegis-apks-"))
    atexit.register(shutil.rmtree, folder, ignore_errors=True)
    if path.suffix.lower() == BUNDLE:
        archive = folder / "bundle.apks"
        _build_apks(path, archive)
        _extract(archive, folder, path.name)
        archive.unlink()
    else:
        _extract(path, folder, path.name)
    _unpacked[key] = folder
    return folder


def has_obb(folder: Path) -> bool:
    """Paketin yanında kurulmayan OBB verisi var mıydı?"""
    return folder.is_dir() and (folder / OBB_MARKER).is_file()


def split_apks(folder: Path) -> list[Path]:
    """Klasördeki APK'lar, temel APK başta."""
    apks = sorted(folder.glob("*.apk"))
    if not apks:
        raise ConfigError(f"{folder}: klasörde .apk yok")
    base = next((p for name in _BASE_NAMES for p in apks if p.name == name), None)
    if base is None:  # .xapk'te temel APK paket adını taşır; parçaların adında "config" geçer
        plain = [p for p in apks if not _CONFIG_NAME.search(p.name)]
        base = max(plain or apks, key=lambda p: p.stat().st_size)
    return [base, *(p for p in apks if p != base)]


def _extract(archive: Path, folder: Path, label: str) -> None:
    try:
        with zipfile.ZipFile(archive) as z:
            infos = z.infolist()
            names = {i.filename for i in infos}
            wanted = [i for i in infos if _wanted(i.filename, "toc.pb" in names)]
            if not wanted:
                raise ConfigError(f"{label}: içinde kurulabilir APK yok")
            if len(wanted) > MAX_APKS or sum(i.file_size for i in wanted) > MAX_TOTAL_BYTES:
                raise ConfigError(f"{label}: paket çok büyük ({len(wanted)} APK)")
            for info in wanted:
                target = folder / PurePosixPath(info.filename.replace("\\", "/")).name
                if target.exists():
                    raise ConfigError(f"{label}: aynı adlı iki APK: {target.name}")
                with z.open(info) as source, target.open("wb") as out:
                    shutil.copyfileobj(source, out, 1024 * 1024)
            if any(n.lower().endswith(".obb") for n in names):
                (folder / OBB_MARKER).write_text("", encoding="utf-8")
    except (zipfile.BadZipFile, NotImplementedError, RuntimeError, OSError) as exc:
        raise ConfigError(f"{label}: paket açılamadı (şifreli ya da bozuk olabilir): {exc}") from exc


def _wanted(name: str, from_bundletool: bool) -> bool:
    path = PurePosixPath(name.replace("\\", "/"))
    if path.suffix.lower() != ".apk":
        return False
    if from_bundletool:  # standalones/ yalnızca Android 5 öncesi, instant- yalnızca hazır uygulamalar içindir
        return path.name == "universal.apk" or (
            path.parts[:1] == ("splits",) and not path.name.startswith("instant-")
        )
    return len(path.parts) == 1


# ------------------------------------------------------------ bundletool
def _build_apks(bundle: Path, out: Path) -> None:
    command = _bundletool()
    keystore = _debug_keystore()
    done = _run(
        [
            *command,
            "build-apks",
            f"--bundle={bundle}",
            f"--output={out}",
            "--mode=universal",
            f"--ks={keystore}",
            "--ks-pass=pass:android",
            "--ks-key-alias=androiddebugkey",
            "--key-pass=pass:android",
        ],
        f"{bundle.name}: bundletool çalıştırılamadı",
    )
    if done.returncode != 0 or not out.is_file():
        tail = (done.stderr or done.stdout).strip()[-600:]
        raise ConfigError(f"{bundle.name}: bundletool APK üretemedi: {tail}")


def _bundletool() -> list[str]:
    given = os.environ.get(BUNDLETOOL_ENV, "").strip()
    if given:
        if not Path(given).is_file():
            raise ConfigError(f"{BUNDLETOOL_ENV}: dosya yok: {given}")
        return [_java("java"), "-jar", given] if given.lower().endswith(".jar") else [given]
    found = shutil.which("bundletool")
    if found is None:
        raise ConfigError(f".aab doğrudan kurulamaz; {BUNDLETOOL_HINT}")
    return [found]


def _java(tool: str) -> str:
    home = os.environ.get("JAVA_HOME")
    if home:
        candidate = shutil.which(tool, path=str(Path(home) / "bin"))
        if candidate:
            return candidate
    found = shutil.which(tool)
    if found is None:
        raise ConfigError(f"`{tool}` bulunamadı: .aab için Java (JDK 17) gerekli")
    return found


def _debug_keystore() -> Path:
    """Android Studio'nun hata ayıklama anahtarı; yoksa ~/.aegis altında kalıcı bir tane üretilir. Kalıcı
    olması gerekir: imza her koşuda değişseydi kurulu uygulamanın üzerine kurulamazdı."""
    studio = Path.home() / ".android" / "debug.keystore"
    if studio.is_file():
        return studio
    own = Path.home() / ".aegis" / "debug.keystore"
    if own.is_file():
        return own
    own.parent.mkdir(parents=True, exist_ok=True)
    done = _run(
        [
            _java("keytool"),
            "-genkeypair",
            "-keystore",
            str(own),
            *_KEY_ARGS,
            "-keyalg",
            "RSA",
            "-keysize",
            "2048",
            "-validity",
            "10000",
            "-dname",
            "CN=Android Debug,O=Android,C=US",
        ],
        "keytool çalıştırılamadı",
    )
    if done.returncode != 0 or not own.is_file():
        raise ConfigError(f"imza anahtarı üretilemedi: {(done.stderr or done.stdout).strip()[-300:]}")
    return own


def _run(argv: list[str], failure: str) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            argv,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=BUNDLETOOL_TIMEOUT_S,
            check=False,
            stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ConfigError(f"{failure}: {exc}") from exc
