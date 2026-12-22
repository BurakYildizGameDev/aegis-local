"""Windows ajan paketi: gömülü Python + kilitli bağımlılıklar + aegis (W11).

    uv run python scripts/build_agent_win.py --arch x64 --out dist

Hedef makinede Python ya da uv gerekmez; zip açılır, `baslat.cmd` çalıştırılır. Tekerlekler hedef platform için
indirildiğinden paket Linux'ta da üretilir. Bağımlılık sürümleri ve karmaları `uv.lock`'tan gelir.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import re
import subprocess
import tempfile
import urllib.request
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
PYTHON = "3.12.10"  # python.org'un Windows ikilisi yayımladığı son 3.12
# mimari → (python.org adı, uv platformu, zip'in SHA-256'sı)
ARCHES = {
    "x64": (
        "amd64",
        "x86_64-pc-windows-msvc",
        "4acbed6dd1c744b0376e3b1cf57ce906f9dc9e95e68824584c8099a63025a3c3",
    ),
    "arm64": (
        "arm64",
        "aarch64-pc-windows-msvc",
        "3065efc3d382d1cda66757ac71ade11904fa6e350f5a97eb74811acd71ba5532",
    ),
}
# Gömülü Python PYTHON* değişkenlerini okumaz; UTF-8 kipi bu yüzden bayrakla açılır.
START_CMD = """@echo off
rem AegisLocal Windows ajani. Masaustunde acilan bir pencereden calistirin (SSH ya da hizmet olarak degil).
"%~dp0python\\python.exe" -X utf8 -m aegis agent serve --driver windows --allow-unisolated \
--token-file "%~dp0ajan.token" --port 7700 %*
"""
README = """AegisLocal {version} Windows ajanı ({arch})

1. Bu klasörü test makinesine (tercihen sanal makineye) açın.
2. Masaüstünde baslat.cmd dosyasını çalıştırın. Python kurmanız gerekmez.
3. Oluşan ajan.token dosyasını motorun çalıştığı makineye güvenli bir yoldan kopyalayın.
4. O makinede:
   aegis run -p windows -a uygulama.exe --driver-endpoint 127.0.0.1:7700 --token-file ajan.token

Ajan gerçek masaüstüne fare ve klavye girdisi gönderir. Bağlantı şifrelenmez; SSH tüneli kullanın.
Ayrıntı: https://github.com/BurakYildizGameDev/aegis-local/blob/main/docs/kullanim/11-uzak-ajan.md
"""


def version() -> str:
    text = (REPO / "src" / "aegis" / "__init__.py").read_text(encoding="utf-8")
    found = re.search(r'__version__ = "([^"]+)"', text)
    if found is None:
        raise SystemExit("sürüm okunamadı")
    return found[1]


def fetch_python(arch: str) -> bytes:
    name, _, expected = ARCHES[arch]
    url = f"https://www.python.org/ftp/python/{PYTHON}/python-{PYTHON}-embed-{name}.zip"
    with urllib.request.urlopen(url, timeout=120) as response:
        data: bytes = response.read()
    actual = hashlib.sha256(data).hexdigest()
    if actual != expected:
        raise SystemExit(f"{url}: SHA-256 beklenen {expected}, bulunan {actual}")
    return data


def install(arch: str, target: Path) -> None:
    """Kilitli bağımlılıklar ve aegis'in kendisi `target` içine kurulur."""
    with tempfile.TemporaryDirectory() as tmp:
        lock = Path(tmp) / "kilit.txt"
        subprocess.run(
            ["uv", "export", "--locked", "--quiet", "--extra", "windows", "--no-emit-project", "-o", str(lock)],
            cwd=REPO,
            check=True,
        )
        subprocess.run(["uv", "build", "--quiet", "--wheel", "--out-dir", tmp], cwd=REPO, check=True)
        [wheel] = Path(tmp).glob("*.whl")
        common = ["uv", "pip", "install", "--quiet", "--target", str(target), "--python-version", "3.12"]
        common += ["--python-platform", ARCHES[arch][1], "--only-binary", ":all:"]
        subprocess.run([*common, "--require-hashes", "-r", str(lock)], cwd=REPO, check=True)
        subprocess.run([*common, "--no-deps", str(wheel)], cwd=REPO, check=True)


def pack(python_zip: bytes, packages: Path, out: Path, arch: str) -> Path:
    """Paketi yazar: `python/` (gömülü dağıtım + site-packages), `baslat.cmd`, `OKU.txt`."""
    out.mkdir(parents=True, exist_ok=True)
    root = f"aegis-agent-win-{arch}"
    path = out / f"{root}.zip"
    with (
        zipfile.ZipFile(io.BytesIO(python_zip)) as source,
        zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as bundle,
    ):
        for name in source.namelist():
            data = source.read(name)
            if name.endswith("._pth"):  # yalnız burada yazan klasörler aranır
                data = data.rstrip() + b"\r\nLib\\site-packages\r\n"
            bundle.writestr(f"{root}/python/{name}", data)
        for file in sorted(packages.rglob("*")):
            relative = file.relative_to(packages)
            if file.is_file() and relative.parts[0] != "bin" and "__pycache__" not in relative.parts:
                bundle.write(file, f"{root}/python/Lib/site-packages/{relative.as_posix()}")
        bundle.writestr(f"{root}/baslat.cmd", START_CMD.replace("\n", "\r\n"))
        text = README.format(version=version(), arch=arch).replace("\n", "\r\n")
        bundle.writestr(f"{root}/OKU.txt", text.encode("utf-8-sig"))
    return path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--arch", choices=sorted(ARCHES), required=True)
    parser.add_argument("--out", type=Path, default=REPO / "dist")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        packages = Path(tmp) / "paketler"
        install(args.arch, packages)
        path = pack(fetch_python(args.arch), packages, args.out, args.arch)
    print(f"{path} ({path.stat().st_size / 1048576:.1f} MB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
