"""WindowsStaticAnalyzer: girdi türleri, kendi ikilisi/çalışma zamanı ayrımı, iç içe paketler, ipuçları ve
`aegis static` platform seçimi (ADR 0045)."""

from __future__ import annotations

import datetime as dt
import io
import json
import shutil
import zipfile
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from aegis.cli.app import app
from aegis.cli.commands.static import static_platform
from aegis.core.config import StaticSection
from aegis.core.errors import ConfigError
from aegis.core.models import Platform
from aegis.static.base import StaticContext
from aegis.static.windows.analyzer import WindowsStaticAnalyzer

REPO = Path(__file__).resolve().parents[4]
PE = REPO / "tests" / "fixtures" / "windows" / "pe"
MSI = REPO / "tests" / "fixtures" / "windows" / "msi"
TODAY = dt.date(2026, 12, 19)
HARDENING = {"STATIC-WIN-001", "STATIC-WIN-002", "STATIC-WIN-003", "STATIC-WIN-004", "STATIC-WIN-005"}

MANIFEST = b"""<?xml version="1.0" encoding="utf-8"?>
<Package xmlns="http://schemas.microsoft.com/appx/manifest/foundation/windows10"
         xmlns:uap="http://schemas.microsoft.com/appx/manifest/uap/windows10"
         xmlns:rescap="http://schemas.microsoft.com/appx/manifest/foundation/windows10/restrictedcapabilities">
  <Identity Name="Aegis.PaketTest" Publisher="CN=Aegis" Version="1.0.0.0" />
  <Applications>
    <Application Id="App" Executable="app/AegisTargetNative.exe" EntryPoint="Windows.FullTrustApplication">
      <Extensions>
        <uap:Extension Category="windows.protocol"><uap:Protocol Name="AegisNotes" /></uap:Extension>
        <uap:Extension Category="windows.fileTypeAssociation">
          <uap:FileTypeAssociation Name="note">
            <uap:SupportedFileTypes><uap:FileType>.AegisNote</uap:FileType></uap:SupportedFileTypes>
          </uap:FileTypeAssociation>
        </uap:Extension>
      </Extensions>
    </Application>
  </Applications>
  <Capabilities><rescap:Capability Name="runFullTrust" /></Capabilities>
</Package>
"""


def _analyze(path: Path):  # type: ignore[no-untyped-def]
    return WindowsStaticAnalyzer(today=TODAY).analyze(path, StaticContext(StaticSection()))


def _rules_by_file(result) -> dict[str, set[str]]:  # type: ignore[no-untyped-def]
    out: dict[str, set[str]] = {}
    for f in result.findings:
        out.setdefault(f.location.file, set()).add(f.candidate.rule_id)
    return out


def _zip(members: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in members.items():
            z.writestr(name, data)
    return buf.getvalue()


def test_portable_folder_separates_own_runtime_and_apphost(tmp_path: Path) -> None:
    """Kendi native ikilisi kurallara girer; apphost (kardeş .dll'li) ve Microsoft DLL'i girmez."""
    app_dir = tmp_path / "uygulama"
    (app_dir / "sub").mkdir(parents=True)
    shutil.copy(PE / "native" / "x64-insecure.exe", app_dir / "Yardimci.exe")
    shutil.copy(PE / "dotnet" / "AegisTargetWin.exe", app_dir / "AegisTargetWin.exe")
    shutil.copy(PE / "dotnet" / "AegisTargetWin-buggy.dll", app_dir / "AegisTargetWin.dll")
    shutil.copy(PE / "dotnet" / "System.Numerics.dll", app_dir / "System.Numerics.dll")
    (app_dir / "sub" / "appsettings.json").write_text(
        '{"api": "https://api.aegis.test/v1", "key": "AKIA4AEGISJSON7Q2LMN"}', encoding="utf-8"
    )

    result = _analyze(app_dir)
    by_file = _rules_by_file(result)

    assert {"STATIC-WIN-001", "STATIC-WIN-003", "STATIC-WIN-004"} <= by_file["Yardimci.exe"]
    assert not by_file.get("AegisTargetWin.exe", set()) & HARDENING  # apphost
    assert "STATIC-WIN-008" in by_file["AegisTargetWin.dll"]  # WT09
    assert "System.Numerics.dll" not in by_file
    secret_files = {f.location.file for f in result.findings if f.candidate.rule_id == "STATIC-SECRET-AWS"}
    assert "AegisTargetWin.dll" in secret_files  # WT08 (#US yığını)
    assert "sub/appsettings.json" in secret_files
    assert result.stats["binaries_own"] == 3
    assert result.stats["binaries_runtime"] == 1
    assert "api.aegis.test" in result.hints.candidate_hosts
    assert any("çalışma zamanı" in line for line in result.limitations)


def test_findings_are_sorted_and_deterministic(tmp_path: Path) -> None:
    app_dir = tmp_path / "a"
    app_dir.mkdir()
    shutil.copy(PE / "native" / "x86-insecure.exe", app_dir / "b.exe")
    shutil.copy(PE / "native" / "x64-insecure.exe", app_dir / "a.exe")
    first = [f.model_dump(mode="json") for f in _analyze(app_dir).findings]
    second = [f.model_dump(mode="json") for f in _analyze(app_dir).findings]
    assert first == second
    keys = [(f["candidate"]["rule_id"], f["location"]["file"], f["location"]["element"]) for f in first]
    assert keys == sorted(keys)


def test_msi_artifact_tables_custom_action_and_cab_secret() -> None:
    result = _analyze(MSI / "aegis-test-mszip.msi")
    rules = {(f.candidate.rule_id, f.location.file) for f in result.findings}
    assert ("STATIC-WIN-015", "aegis-test-mszip.msi") in rules
    assert ("STATIC-SECRET-AWS", "aegis-test-mszip.msi!/config.ini") in rules
    assert result.app.app_id == "AegisMsiTest"
    assert result.app.version_name == "1.2.3"
    assert result.complete


def test_msi_with_lzx_cab_is_complete() -> None:
    result = _analyze(MSI / "aegis-test-high.msi")
    assert any(f.candidate.rule_id == "STATIC-WIN-015" for f in result.findings)
    rules = {(f.candidate.rule_id, f.location.file) for f in result.findings}
    assert ("STATIC-SECRET-AWS", "aegis-test-high.msi!/config.ini") in rules
    assert result.complete


def test_msix_bundle_manifest_hints_and_nested_binary(tmp_path: Path) -> None:
    native = (PE / "native" / "x64-insecure.exe").read_bytes()
    msix = _zip({"AppxManifest.xml": MANIFEST, "app/AegisTargetNative.exe": native, "resources.pri": b"x"})
    bundle = tmp_path / "paket.msixbundle"
    bundle.write_bytes(_zip({"AegisTarget_x64.msix": msix}))

    result = _analyze(bundle)
    by_file = _rules_by_file(result)
    manifest = "paket.msixbundle!/AegisTarget_x64.msix!/AppxManifest.xml"
    exe = "paket.msixbundle!/AegisTarget_x64.msix!/app/AegisTargetNative.exe"
    assert "STATIC-WIN-011" in by_file[manifest]
    assert {"STATIC-WIN-001", "STATIC-WIN-003"} <= by_file[exe]
    assert result.hints.deep_link_patterns == ("aegisnotes://*",)
    assert result.hints.file_types == (".aegisnote",)
    assert result.app.app_id == "Aegis.PaketTest"


def test_binaries_in_signed_package_are_not_unsigned(tmp_path: Path) -> None:
    """İmza paketin AppxSignature.p7x dosyasındadır; içindeki ikili tek başına imzasız sayılmaz (W9)."""
    native = (PE / "native" / "x64-insecure.exe").read_bytes()
    exe = "app/AegisTargetNative.exe"

    unsigned = tmp_path / "imzasiz.msix"
    unsigned.write_bytes(_zip({"AppxManifest.xml": MANIFEST, exe: native}))
    assert "STATIC-WIN-006" in _rules_by_file(_analyze(unsigned))[f"imzasiz.msix!/{exe}"]

    signed = tmp_path / "imzali.msix"
    signed.write_bytes(_zip({"AppxManifest.xml": MANIFEST, exe: native, "AppxSignature.p7x": b"PKCX"}))
    result = _analyze(signed)
    rules = _rules_by_file(result)[f"imzali.msix!/{exe}"]
    assert "STATIC-WIN-006" not in rules
    assert "STATIC-WIN-001" in rules  # sertleştirme bulguları paket imzasından etkilenmez
    assert result.stats["binaries_package_signed"] == 1

    installed = tmp_path / "kurulu"
    (installed / "app").mkdir(parents=True)
    (installed / exe).write_bytes(native)
    (installed / "AppxManifest.xml").write_bytes(MANIFEST)
    (installed / "AppxSignature.p7x").write_bytes(b"PKCX")
    folder = _analyze(installed)
    assert not any(f.candidate.rule_id == "STATIC-WIN-006" for f in folder.findings)
    assert folder.stats["binaries_package_signed"] == 1


def test_unsafe_package_is_skipped_not_raised(tmp_path: Path) -> None:
    bad = tmp_path / "kotu.msix"
    bad.write_bytes(_zip({"../../disari.dll": b"MZ", "AppxManifest.xml": MANIFEST}))
    result = _analyze(bad)
    assert result.findings == ()
    assert not result.complete
    assert any("yol geçişi" in line for line in result.limitations)

    garbage = tmp_path / "bozuk.msix"
    garbage.write_bytes(b"PK\x03\x04 bozuk")
    assert not _analyze(garbage).complete


def test_corrupt_pe_in_folder_is_skipped(tmp_path: Path) -> None:
    app_dir = tmp_path / "a"
    app_dir.mkdir()
    (app_dir / "bozuk.dll").write_bytes(b"MZ" + b"\x00" * 100)
    shutil.copy(PE / "native" / "x64-secure.exe", app_dir / "iyi.exe")
    result = _analyze(app_dir)
    assert result.stats["binaries_own"] == 1
    assert not result.complete
    assert result.app.launcher_entry == "iyi.exe"


def test_unsupported_or_missing_artifact(tmp_path: Path) -> None:
    other = tmp_path / "not.txt"
    other.write_text("x", encoding="utf-8")
    with pytest.raises(ConfigError):
        _analyze(other)
    with pytest.raises(ConfigError):
        _analyze(tmp_path / "yok.exe")


def test_static_platform_selection(tmp_path: Path) -> None:
    assert static_platform(tmp_path / "a.apk") is Platform.ANDROID
    assert static_platform(tmp_path / "a.msix") is Platform.WINDOWS
    assert static_platform(tmp_path / "a.exe", "android") is Platform.ANDROID
    apk_dir = tmp_path / "apk"
    apk_dir.mkdir()
    (apk_dir / "base.apk").write_bytes(b"PK")
    assert static_platform(apk_dir) is Platform.ANDROID
    win_dir = tmp_path / "win"
    (win_dir / "bin").mkdir(parents=True)
    (win_dir / "bin" / "app.exe").write_bytes(b"MZ")
    assert static_platform(win_dir) is Platform.WINDOWS
    with pytest.raises(ConfigError):
        static_platform(tmp_path / "a.txt")
    with pytest.raises(ConfigError):
        static_platform(win_dir, "macos")


def test_aegis_static_cli_windows_exe(tmp_path: Path) -> None:
    result = CliRunner().invoke(
        app,
        [
            "static",
            "--artifact",
            str(PE / "native" / "x64-insecure.exe"),
            "--out",
            str(tmp_path),
            "--format",
            "json",
            "--fail-on",
            "medium",
        ],
    )
    assert result.exit_code == 1, result.output  # medium bulgu var (STATIC-WIN-001/003)
    run_dir = next(tmp_path.iterdir())
    manifest = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
    assert manifest["platform"] == "windows"
    findings = json.loads((run_dir / "findings.json").read_text(encoding="utf-8"))
    rules = {f["rule_id"] for f in (findings["findings"] if isinstance(findings, dict) else findings)}
    assert {"STATIC-WIN-001", "STATIC-WIN-003", "STATIC-WIN-004"} <= rules


def test_collects_electron_asar_path_for_framework_hint(tmp_path: Path) -> None:
    app_dir = tmp_path / "app"
    (app_dir / "resources").mkdir(parents=True)
    (app_dir / "resources" / "app.asar").write_bytes(b"invalid but named archive")
    (app_dir / "foo.exe").write_bytes((PE / "native" / "x64-insecure.exe").read_bytes())
    assert _analyze(app_dir).hints.ui_frameworks == ("electron",)


def test_dotnet_compared_constants_enter_the_fuzz_dictionary(tmp_path: Path) -> None:
    """(W9, ADR 0047 §6) IL'de karşılaştırılan sabitler sözlüğe girer; ham #US dizgeleri girmez."""
    app_dir = tmp_path / "app"
    app_dir.mkdir()
    (app_dir / "AegisTargetWin.dll").write_bytes((PE / "dotnet" / "AegisTargetWin-buggy.dll").read_bytes())
    constants = {c.value: c for c in _analyze(app_dir).hints.input_constants}
    assert {"boom", "--logout", "aegisnotes://"} <= set(constants)
    assert constants["boom"].source == "dotnet"
    assert "{{ email = {0}, password = {1} }}" not in constants


def test_timeout_skips_remaining_files_and_reports_partial(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """(W9) Windows statik analizi de `static.timeout_s` sınırına uyar; kalan dosyalar sınırlamaya yazılır.

    Saat sahte: her okumada 1 sn ilerler (Windows'ta `time.monotonic` ~15 ms adımlıdır)."""
    import itertools

    from aegis.static.windows import analyzer as analyzer_mod

    tik = itertools.count()
    monkeypatch.setattr(analyzer_mod.time, "monotonic", lambda: float(next(tik)))
    shutil.copy(PE / "native" / "x64-insecure.exe", tmp_path / "app.exe")
    (tmp_path / "ayar.json").write_text('{"a": 1}', encoding="utf-8")
    cfg = StaticSection(timeout_s=0.5)
    result = WindowsStaticAnalyzer(today=TODAY).analyze(tmp_path, StaticContext(cfg))
    assert result.complete is False
    assert result.findings == ()
    assert any("zaman sınırını aştı; 2 dosya incelenmedi" in line for line in result.limitations)


def test_hardening_findings_of_other_binaries_are_grouped(tmp_path: Path) -> None:
    """(W9) Ana exe'nin bulguları ayrı; diğer ikililerinki kural başına tek bulgu (parmak izi sıradan
    bağımsız)."""
    insecure = PE / "native" / "x64-insecure.exe"
    shutil.copy(insecure, tmp_path / "app.exe")
    for ad in ("c.dll", "a.dll", "b.dll"):
        shutil.copy(insecure, tmp_path / ad)
    result = _analyze(tmp_path)
    by_rule: dict[str, list[Any]] = {}
    for f in result.findings:
        by_rule.setdefault(f.candidate.rule_id, []).append(f)
    cfg = by_rule["STATIC-WIN-004"]
    assert sorted(f.location.file for f in cfg) == ["a.dll", "app.exe"]
    grup = next(f for f in cfg if f.location.file == "a.dll")
    assert grup.location.element == "+3"
    assert grup.candidate.fingerprint_key == "group|STATIC-WIN-004"
    assert "(3 ikili)" in grup.candidate.title
    assert "a.dll, b.dll, c.dll" in grup.candidate.description
    ana = next(f for f in cfg if f.location.file == "app.exe")
    assert ana.candidate.fingerprint_key == "app.exe|DllCharacteristics.GUARD_CF"


def test_java_runtime_and_qt_plugins_are_runtime_and_jimage_javafx(tmp_path: Path) -> None:
    """(W9) jpackage düzeni: `runtime/` altındaki ikililer ve Qt eklentileri incelenmez; jlink imajındaki
    JavaFX tanınır (JabRef 6.0 ilk turda `swing` sanıldı)."""
    insecure = PE / "native" / "x64-insecure.exe"
    shutil.copy(insecure, tmp_path / "JabRef.exe")
    (tmp_path / "runtime" / "bin").mkdir(parents=True)
    (tmp_path / "runtime" / "lib").mkdir(parents=True)
    shutil.copy(insecure, tmp_path / "runtime" / "bin" / "jvm.dll")
    shutil.copy(insecure, tmp_path / "runtime" / "bin" / "net.dll")
    shutil.copy(insecure, tmp_path / "runtime" / "bin" / "awt.dll")
    modules = tmp_path / "runtime" / "lib" / "modules"
    modules.write_bytes(bytes.fromhex("dadafeca") + b"\x00" * 64 + b"/javafx.graphics/" + b"\x00" * 16)
    (tmp_path / "platforms").mkdir()
    shutil.copy(insecure, tmp_path / "Qt6Core.dll")
    shutil.copy(insecure, tmp_path / "platforms" / "qwindows.dll")
    shutil.copy(insecure, tmp_path / "platforms" / "qoffscreen.dll")

    result = _analyze(tmp_path)
    files = {f.location.file for f in result.findings}
    assert files == {"JabRef.exe"}
    assert result.stats["binaries_own"] == 1
    assert result.stats["binaries_runtime"] == 6
    assert "javafx" in result.hints.ui_frameworks
    assert "swing" not in result.hints.ui_frameworks

    modules.write_bytes(bytes.fromhex("dadafeca") + b"\x00" * 64)
    assert _analyze(tmp_path).hints.ui_frameworks.count("swing") == 1


def test_runtime_named_binary_is_counted_without_parsing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """(W9b) Adı çalışma zamanı desenine uyan DLL ayrıştırılmaz; kendi ikilisinin dizgeleri yine çıkarılır."""
    from aegis.static.windows import pe as pe_module

    app_dir = tmp_path / "uygulama"
    app_dir.mkdir()
    shutil.copy(PE / "native" / "x64-insecure.exe", app_dir / "Yardimci.exe")
    shutil.copy(PE / "native" / "x64-insecure.exe", app_dir / "vcruntime140.dll")
    seen: list[str] = []
    real = pe_module.analyze_pe

    def spy(data: bytes, rel_path: str, **kwargs: Any) -> Any:
        seen.append(rel_path)
        return real(data, rel_path, **kwargs)

    monkeypatch.setattr(pe_module, "analyze_pe", spy)
    result = _analyze(app_dir)
    assert seen == ["Yardimci.exe"]
    assert result.stats["binaries_runtime"] == 1
    assert result.stats["binaries_own"] == 1
