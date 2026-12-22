"""Windows ajan paketi: gömülü Python paketleri bulmalı, başlatıcı kendi klasöründen çalışmalı (W11)."""

from __future__ import annotations

import importlib.util
import io
import zipfile
from pathlib import Path

_SPEC = importlib.util.spec_from_file_location(
    "build_agent_win", Path(__file__).resolve().parents[3] / "scripts" / "build_agent_win.py"
)
assert _SPEC is not None
assert _SPEC.loader is not None
build = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(build)


def _python_zip() -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as bundle:
        bundle.writestr("python.exe", b"MZ")
        bundle.writestr("python312._pth", b"python312.zip\r\n.\r\n\r\n#import site\r\n")
    return buffer.getvalue()


def test_bundle_layout(tmp_path: Path) -> None:
    packages = tmp_path / "paketler"
    for name in ("aegis/__main__.py", "aegis/__pycache__/x.pyc", "bin/aegis"):
        (packages / name).parent.mkdir(parents=True, exist_ok=True)
        (packages / name).write_text("", encoding="utf-8")
    path = build.pack(_python_zip(), packages, tmp_path / "out", "x64")
    root = "aegis-agent-win-x64"
    with zipfile.ZipFile(path) as bundle:
        assert set(bundle.namelist()) == {
            f"{root}/python/python.exe",
            f"{root}/python/python312._pth",
            f"{root}/python/Lib/site-packages/aegis/__main__.py",
            f"{root}/baslat.cmd",
            f"{root}/OKU.txt",
        }
        pth = bundle.read(f"{root}/python/python312._pth").decode().splitlines()
        assert pth[:2] == ["python312.zip", "."]
        assert pth[-1] == "Lib\\site-packages"
        start = bundle.read(f"{root}/baslat.cmd").decode("ascii")
        assert '"%~dp0python\\python.exe" -X utf8 -m aegis agent serve --driver windows' in start
        assert build.version() in bundle.read(f"{root}/OKU.txt").decode("utf-8-sig")
