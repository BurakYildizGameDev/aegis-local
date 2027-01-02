"""Windows analyzer için ek girdi ve kısmi sonuç testleri."""

from __future__ import annotations

import struct
from collections.abc import Callable
from pathlib import Path

import pytest
from click import unstyle

from aegis.core.config import StaticSection
from aegis.core.hints import StaticResult
from aegis.static.base import StaticContext
from aegis.static.windows import analyzer as analyzer_module
from aegis.static.windows.analyzer import WindowsStaticAnalyzer
from aegis.static.windows.dotnet import BUNDLE_SIGNATURE

ROOT = Path(__file__).resolve().parents[4]
PE_DIR = ROOT / "tests" / "fixtures" / "windows" / "pe"


def _analyze(path: Path) -> StaticResult:
    return WindowsStaticAnalyzer().analyze(path, StaticContext(StaticSection()))


def _seven_bit(value: int) -> bytes:
    encoded = bytearray()
    while value >= 128:
        encoded.append((value & 127) | 128)
        value >>= 7
    encoded.append(value)
    return bytes(encoded)


def _lp_text(value: str) -> bytes:
    raw = value.encode("utf-8")
    return _seven_bit(len(raw)) + raw


def _bundle(apphost: bytes, member: bytes, member_name: str) -> bytes:
    data = bytearray(apphost)
    member_offset = len(data)
    data.extend(member)
    header_offset = len(data)
    data.extend(struct.pack("<IIi", 6, 0, 1))
    data.extend(_lp_text("test bundle"))
    data.extend(struct.pack("<qqqqQ", 0, 0, 0, 0, 0))
    data.extend(struct.pack("<qqqB", member_offset, len(member), 0, 1))
    data.extend(_lp_text(member_name))
    signature_at = data.find(BUNDLE_SIGNATURE)
    assert signature_at >= 8
    data[signature_at - 8 : signature_at] = struct.pack("<q", header_offset)
    return bytes(data)


def test_single_exe_is_analyzed_as_application(tmp_path: Path) -> None:
    """Tek EXE girdisi uygulama başlatıcısı olarak raporlanır."""
    exe = tmp_path / "app.exe"
    exe.write_bytes((PE_DIR / "native" / "x64-insecure.exe").read_bytes())

    result = _analyze(exe)

    assert result.app.launcher_entry == "app.exe"
    assert result.stats["binaries_own"] == 1
    assert result.complete


def test_unreadable_folder_file_is_reported_as_limitation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Okuma hatası diğer klasör girdilerini durdurmadan kısmi sonuçta görünür."""
    good = tmp_path / "good.exe"
    bad = tmp_path / "broken.json"
    good.write_bytes((PE_DIR / "native" / "x64-secure.exe").read_bytes())
    bad.write_text("{}", encoding="utf-8")
    real_read: Callable[[Path], bytes] = Path.read_bytes

    def read(path: Path) -> bytes:
        if path == bad:
            raise PermissionError("test")
        return real_read(path)

    monkeypatch.setattr(Path, "read_bytes", read)
    result = _analyze(tmp_path)

    assert result.stats["binaries_own"] == 1
    assert result.complete is False
    assert any("broken.json: okunamadı (PermissionError)" in unstyle(line) for line in result.limitations)


def test_oversized_exe_is_skipped_and_reported(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Boyut sınırını aşan girdi analiz edilmeden kısmi sonuçta belirtilir."""
    exe = tmp_path / "large.exe"
    exe.write_bytes(b"MZ" + b"x" * 30)
    monkeypatch.setattr(analyzer_module, "MAX_PE_BYTES", 16)

    result = _analyze(exe)

    assert result.stats["binaries_own"] == 0
    assert result.complete is False
    assert any("boyut sınırı aşıldı" in unstyle(line) for line in result.limitations)


def test_analyzer_scans_text_embedded_in_single_file_bundle(tmp_path: Path) -> None:
    """Tek dosya EXE içindeki gömülü yapılandırma metni sır taramasına girer."""
    apphost = (PE_DIR / "dotnet" / "AegisTargetWin.exe").read_bytes()
    payload = b'{"access_key":"AKIA4AEGISJSON7Q2LMN"}'
    bundle = tmp_path / "bundled.exe"
    bundle.write_bytes(_bundle(apphost, payload, "settings.json"))

    result = _analyze(bundle)
    secrets = [f for f in result.findings if f.candidate.rule_id == "STATIC-SECRET-AWS"]

    assert len(secrets) == 1
    assert secrets[0].location.file == "bundled.exe"  # baytlar önce EXE içinde görülür
    assert result.complete
