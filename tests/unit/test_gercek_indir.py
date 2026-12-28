"""Gerçek uygulama turunun APK indirmesi: yansıya geçiş ve özet denetimi."""

from __future__ import annotations

import hashlib
import runpy
from pathlib import Path
from typing import Any

import pytest

SCRIPT = Path(__file__).parents[2] / "scripts/ci/gercek/indir.py"
APK = b"dogru apk"


@pytest.fixture
def module(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    names = runpy.run_path(str(SCRIPT))["indir"].__globals__
    listing = tmp_path / "liste.yaml"
    listing.write_text(
        "uygulamalar:\n  app:\n    paket: com.x\n    surum_kodu: 1\n"
        f"    sha256: {hashlib.sha256(APK).hexdigest()}\n",
        encoding="utf-8",
    )
    monkeypatch.setitem(names, "LISTE", listing)
    monkeypatch.setattr("time.sleep", lambda _s: None)
    return names


def serve(module: dict[str, Any], answers: list[bytes | None]) -> list[str]:
    asked: list[str] = []

    def write(url: str, target: Path) -> None:
        asked.append(url)
        body = answers[min(len(asked), len(answers)) - 1]
        if body is None:
            raise OSError("502")
        target.write_bytes(body)

    module["_yaz"] = write
    return asked


def test_next_mirror_is_used_when_one_is_down_or_sends_a_wrong_file(
    module: dict[str, Any], tmp_path: Path
) -> None:
    asked = serve(module, [None, b"bozuk", APK])
    path, package = module["indir"]("app", tmp_path / "apk")
    assert (path.read_bytes(), package, len(set(asked))) == (APK, "com.x", 3)


def test_wrong_file_is_never_accepted(module: dict[str, Any], tmp_path: Path) -> None:
    serve(module, [b"bozuk"])
    with pytest.raises(SystemExit):
        module["indir"]("app", tmp_path / "apk")
    assert not list((tmp_path / "apk").iterdir())
