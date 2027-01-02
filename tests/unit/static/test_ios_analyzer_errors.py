"""iOS paketlerinin bozuk girdi ve eksik gizlilik alanı davranışları."""

from __future__ import annotations

import plistlib
import zipfile
from pathlib import Path
from typing import Any

import pytest
from tests.unit.static.ios.test_ios_static import build_macho

from aegis.core.config import StaticSection
from aegis.core.errors import ConfigError
from aegis.core.hints import StaticResult
from aegis.drivers.ios.app import read_app
from aegis.static.base import StaticContext, UnsafeArchive
from aegis.static.ios.analyzer import IosStaticAnalyzer


def _info() -> dict[str, Any]:
    return {"CFBundleExecutable": "Demo", "CFBundleIdentifier": "test.demo"}


def _ipa(path: Path, info: bytes, binary: bytes = b"not macho") -> Path:
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("Payload/Demo.app/Info.plist", info)
        archive.writestr("Payload/Demo.app/Demo", binary)
    return path


def _analyze(path: Path) -> StaticResult:
    return IosStaticAnalyzer().analyze(path, StaticContext(StaticSection()))


@pytest.mark.parametrize("contents", [b"", b"<plist><dict>", b"bplist00" + b"\xff" * 32])
def test_static_analysis_rejects_unreadable_info_plist(tmp_path: Path, contents: bytes) -> None:
    """Bozuk Info.plist için analiz okunamadı hatasıyla durur."""
    with pytest.raises(ConfigError, match=r"Info\.plist okunamadı"):
        _analyze(_ipa(tmp_path / "broken.ipa", contents))


def test_static_analysis_accepts_binary_info_plist(tmp_path: Path) -> None:
    """Apple ikili plist biçimindeki geçerli paket bilgisi okunur."""
    path = _ipa(tmp_path / "binary.ipa", plistlib.dumps(_info(), fmt=plistlib.FMT_BINARY))
    assert _analyze(path).app.app_id == "test.demo"


def test_static_analysis_rejects_multiple_apps(tmp_path: Path) -> None:
    """Bir IPA'da birden çok uygulama varsa paket seçimi belirsiz kalmaz."""
    path = tmp_path / "multiple.ipa"
    with zipfile.ZipFile(path, "w") as archive:
        for name in ("One", "Two"):
            root = f"Payload/{name}.app/"
            archive.writestr(root + "Info.plist", plistlib.dumps(_info()))
    with pytest.raises(ConfigError, match=r"bir \.app bekleniyordu, 2 bulundu"):
        _analyze(path)


def test_static_analysis_rejects_windows_style_zip_traversal(tmp_path: Path) -> None:
    """Ters eğik çizgili ZIP yol kaçışı paketi reddettirir."""
    path = tmp_path / "escape.ipa"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(r"Payload\Demo.app\..\..\outside", b"x")
    with pytest.raises(UnsafeArchive):
        _analyze(path)


def test_unreadable_macho_marks_result_incomplete(tmp_path: Path) -> None:
    """Kesik Mach-O başlığı raporda atlama olarak görünür ve sonucu eksik yapar."""
    path = _ipa(tmp_path / "truncated.ipa", plistlib.dumps(_info()), b"\xcf\xfa\xed\xfe")
    result = _analyze(path)
    assert not result.complete
    assert any("Mach-O başlığı okunamadı" in line for line in result.limitations)


def test_missing_privacy_description_is_reported(tmp_path: Path) -> None:
    """Kamera sınıfı kullanan ikili için eksik kullanıcı açıklaması bulgu üretir."""
    path = _ipa(
        tmp_path / "privacy.ipa",
        plistlib.dumps(_info()),
        build_macho(("_OBJC_CLASS_$_AVCaptureDevice",)),
    )
    result = _analyze(path)
    assert any(
        item.candidate.rule_id == "STATIC-IOS-010" and item.location.element == "AVCaptureDevice"
        for item in result.findings
    )


@pytest.mark.parametrize("data", [b"", b"not a plist", plistlib.dumps(["wrong root"])])
def test_simulator_app_rejects_invalid_info_plist(tmp_path: Path, data: bytes) -> None:
    """Simülatör uygulaması plist yoksa, bozuksa ya da sözlük değilse açılmaz."""
    app = tmp_path / "Demo.app"
    app.mkdir()
    (app / "Info.plist").write_bytes(data)
    with pytest.raises(ConfigError):
        read_app(app)
