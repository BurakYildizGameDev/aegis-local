"""Android APK okuma, ZIP güvenliği, kaynak çözümleme ve kod geçişi birim testleri.

Hedef: `src/aegis/static/android_apk.py`. Küçük sentetik ZIP/APK girdileri ve androguard arayüzlü sahte
nesnelerle bozuk, eksik, büyük ve beklenmedik adlı arşivleri, kaynak/NSC/imza okumasını ve `full` kod
geçişini doğrular.
"""

from __future__ import annotations

import datetime as dt
import struct
import sys
import types
import xml.etree.ElementTree as ET
import zipfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast

import pytest

from aegis.core import apk_package
from aegis.core.config import StaticSection
from aegis.core.errors import ConfigError
from aegis.static import android_apk
from aegis.static.android_apk import AndroidApkAnalyzer, code_payload, dex_methods
from aegis.static.android_rules.code import Instr, MethodIR
from aegis.static.base import StaticContext, UnsafeArchive

_ANDROID_NS = 'xmlns:android="http://schemas.android.com/apk/res/android"'
_ADD_URI = "Landroid/content/UriMatcher;->addURI(Ljava/lang/String;Ljava/lang/String;I)V"
_GET_STRING_EXTRA = "Landroid/content/Intent;->getStringExtra(Ljava/lang/String;)Ljava/lang/String;"
_AWS_KEY_1 = "AKIA" + "Q7W9M2X4R8T3N5P6"
_AWS_KEY_2 = "AKIA" + "Z8K3V6B9C2F4H7J5"
_AWS_KEY_3 = "ASIA" + "P4D7G2L9M5Q8W3Y6"
_AWS_KEY_4 = "ASIA" + "R9K2N6V8X3B5M7Q4"
_ONE_MIB = 1024 * 1024
_TWO_GIB = 2 * 1024**3


def _manifest_xml(
    *,
    package: str = "com.ornek.uyg",
    app_attrs: str = 'android:allowBackup="false"',
    app_body: str = "",
    extra: str = "",
    target_sdk: int = 36,
    min_sdk: int = 26,
) -> ET.Element:
    text = (
        f'<manifest {_ANDROID_NS} package="{package}">'
        f'<uses-sdk android:minSdkVersion="{min_sdk}" android:targetSdkVersion="{target_sdk}"/>'
        f"{extra}<application {app_attrs}>{app_body}</application></manifest>"
    )
    return ET.fromstring(text)


def _write_zip(
    path: Path,
    members: list[tuple[str, bytes]] | dict[str, bytes],
    *,
    compress: int = zipfile.ZIP_DEFLATED,
) -> Path:
    items = members.items() if isinstance(members, dict) else members
    with zipfile.ZipFile(path, "w", compress) as archive:
        for name, data in items:
            info = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
            info.compress_type = compress
            archive.writestr(info, data)
    return path


def _patch_zip_uncompressed_size(path: Path, size: int) -> None:
    """ZIP merkezi dizinindeki tüm girdilerin açılmış boyut alanını günceller."""
    raw = bytearray(path.read_bytes())
    cursor = 0
    patched = 0
    while True:
        pos = raw.find(b"PK\x01\x02", cursor)
        if pos == -1:
            break
        struct.pack_into("<I", raw, pos + 24, size)
        cursor = pos + 46
        patched += 1
    assert patched > 0
    path.write_bytes(bytes(raw))


def _corrupt_stored_entry(path: Path, payload: bytes) -> None:
    """ZIP_STORED üyenin gövdesindeki ilk baytı bozarak CRC-32 hatası üretir."""
    raw = bytearray(path.read_bytes())
    idx = raw.index(payload)
    raw[idx] ^= 0xFF
    path.write_bytes(bytes(raw))


def _elf64_load(align: int) -> bytes:
    """Tek PT_LOAD bölümlü en küçük geçerli 64-bit küçük uçlu ELF."""
    header = b"\x7fELF\x02\x01\x01" + bytes(9) + struct.pack("<HHIQQQI", 3, 183, 1, 0, 64, 0, 0)
    header += struct.pack("<HHHHHH", 64, 56, 1, 0, 0, 0)
    phdr = struct.pack("<IIQQQQQQ", 1, 5, 0, 0, 0, 0, 0, align)
    return header + phdr


def _elf64_rodata(*texts: str) -> bytes:
    """`.rodata` bölümü metinler içeren en küçük geçerli 64-bit ELF."""
    body = b"".join(t.encode("latin-1") + b"\x00" for t in texts)
    names = b"\x00.rodata\x00.shstrtab\x00"
    head = 64
    table = head + len(body) + len(names)
    sections = [
        (0, 0, 0, 0, 0, 0),
        (1, 1, 2, 0, head, len(body)),
        (9, 3, 0, 0, head + len(body), len(names)),
    ]
    header = bytearray(head)
    header[:6] = b"\x7fELF\x02\x01"
    struct.pack_into("<Q", header, 0x28, table)
    struct.pack_into("<HHH", header, 0x3A, 64, 3, 2)
    packed = b"".join(struct.pack("<IIQQQQ", *s).ljust(64, b"\x00") for s in sections)
    return bytes(header) + body + names + packed


@dataclass(frozen=True)
class FakeSubject:
    human_friendly: str


@dataclass(frozen=True)
class FakeCert:
    subject: FakeSubject


class BrokenCert:
    @property
    def subject(self) -> FakeSubject:
        raise RuntimeError("bozuk sertifika öznesi")


@dataclass
class FakeARSC:
    configs: dict[int, list[tuple[str, Any]]] = field(default_factory=dict)
    strings_by_pkg: dict[str, str | bytes | Exception] = field(default_factory=dict)

    def get_resolved_res_configs(self, res_id: int) -> list[tuple[str, Any]]:
        if res_id not in self.configs:
            raise ValueError(f"bilinmeyen kaynak: {res_id:#x}")
        return list(self.configs[res_id])

    def get_packages_names(self) -> list[str]:
        return list(self.strings_by_pkg)

    def get_string_resources(self, package: str) -> str | bytes:
        val = self.strings_by_pkg[package]
        if isinstance(val, Exception):
            raise val
        return val


class FakeAXMLPrinter:
    def __init__(self, data: bytes) -> None:
        self._data = data

    def get_xml(self) -> bytes:
        return self._data


@dataclass
class FakeAPKConfig:
    manifest: ET.Element = field(default_factory=_manifest_xml)
    valid: bool = True
    init_error: Exception | None = None
    package: str = "com.ornek.uyg"
    target_sdk: str | None = "36"
    min_sdk: str | None = "26"
    version_name: str | None = "1.2.3"
    version_code: str | None = "42"
    main_activity: str | None = "com.ornek.uyg.MainActivity"
    v1: bool = False
    v2: bool = True
    v3: bool = False
    certs: list[Any] | Exception = field(
        default_factory=lambda: [FakeCert(FakeSubject("CN=Ornek Yayinci, O=Ornek"))]
    )
    arsc: FakeARSC | Exception | None = None
    arsc_calls: int = 0
    dex_names: list[str] = field(default_factory=list)


class FakeAPK:
    """androguard `APK` arayüzünü ZIP dosyası üzerinden sunan sahte nesne."""

    def __init__(self, path: str, cfg: FakeAPKConfig) -> None:
        if cfg.init_error is not None:
            raise cfg.init_error
        self.path = Path(path)
        self.cfg = cfg

    def is_valid_APK(self) -> bool:
        return self.cfg.valid

    def get_files(self) -> list[str]:
        with zipfile.ZipFile(self.path) as archive:
            return archive.namelist()

    def get_file(self, name: str) -> bytes:
        with zipfile.ZipFile(self.path) as archive:
            return archive.read(name)

    def get_android_manifest_xml(self) -> ET.Element:
        return self.cfg.manifest

    def get_target_sdk_version(self) -> str | None:
        return self.cfg.target_sdk

    def get_min_sdk_version(self) -> str | None:
        return self.cfg.min_sdk

    def get_package(self) -> str:
        return self.cfg.package

    def is_signed_v1(self) -> bool:
        return self.cfg.v1

    def is_signed_v2(self) -> bool:
        return self.cfg.v2

    def is_signed_v3(self) -> bool:
        return self.cfg.v3

    def get_certificates(self) -> list[Any]:
        if isinstance(self.cfg.certs, Exception):
            raise self.cfg.certs
        return list(self.cfg.certs)

    def get_android_resources(self) -> FakeARSC | None:
        self.cfg.arsc_calls += 1
        if isinstance(self.cfg.arsc, Exception):
            raise self.cfg.arsc
        return self.cfg.arsc

    def get_androidversion_name(self) -> str | None:
        return self.cfg.version_name

    def get_androidversion_code(self) -> str | None:
        return self.cfg.version_code

    def get_main_activity(self) -> str | None:
        return self.cfg.main_activity

    def get_dex_names(self) -> list[str]:
        return list(self.cfg.dex_names)


@dataclass(frozen=True)
class FakeInstr:
    op: str
    out: str

    def get_name(self) -> str:
        return self.op

    def get_output(self) -> str:
        return self.out


@dataclass
class FakeMethod:
    name: str
    descriptor: str
    instrs: list[FakeInstr] | Exception

    def get_name(self) -> str:
        return self.name

    def get_descriptor(self) -> str:
        return self.descriptor

    def get_instructions(self) -> list[FakeInstr]:
        if isinstance(self.instrs, Exception):
            raise self.instrs
        return list(self.instrs)


@dataclass
class FakeClass:
    name: str
    methods: list[FakeMethod]
    interfaces: list[str] | None = None
    superclass: str | None = None

    def get_name(self) -> str:
        return self.name

    def get_interfaces(self) -> list[str] | None:
        return self.interfaces

    def get_superclassname(self) -> str | None:
        return self.superclass

    def get_methods(self) -> list[FakeMethod]:
        return list(self.methods)


class FakeDEX:
    def __init__(self, classes: list[FakeClass]) -> None:
        self._classes = classes

    def get_classes(self) -> list[FakeClass]:
        return list(self._classes)


class FakeConnection:
    def __init__(self) -> None:
        self.messages: list[tuple[Any, ...]] = []
        self.closed = False

    def send(self, obj: tuple[Any, ...]) -> None:
        self.messages.append(obj)

    def close(self) -> None:
        self.closed = True


def _install_fake_androguard(
    monkeypatch: pytest.MonkeyPatch,
    cfg: FakeAPKConfig | None = None,
    *,
    dex_factory: Callable[[bytes], FakeDEX] | None = None,
) -> FakeAPKConfig:
    active = cfg if cfg is not None else FakeAPKConfig()

    def make_apk(path: str) -> FakeAPK:
        return FakeAPK(path, active)

    def make_dex(data: bytes) -> FakeDEX:
        return dex_factory(data) if dex_factory is not None else FakeDEX([])

    apk_mod = types.ModuleType("androguard.core.apk")
    axml_mod = types.ModuleType("androguard.core.axml")
    dex_mod = types.ModuleType("androguard.core.dex")
    core_mod = types.ModuleType("androguard.core")
    root_mod = types.ModuleType("androguard")

    apk_mod.__dict__["APK"] = make_apk
    axml_mod.__dict__["AXMLPrinter"] = FakeAXMLPrinter
    dex_mod.__dict__["DEX"] = make_dex
    core_mod.__dict__["apk"] = apk_mod
    core_mod.__dict__["axml"] = axml_mod
    core_mod.__dict__["dex"] = dex_mod
    root_mod.__dict__["core"] = core_mod

    monkeypatch.setitem(sys.modules, "androguard", root_mod)
    monkeypatch.setitem(sys.modules, "androguard.core", core_mod)
    monkeypatch.setitem(sys.modules, "androguard.core.apk", apk_mod)
    monkeypatch.setitem(sys.modules, "androguard.core.axml", axml_mod)
    monkeypatch.setitem(sys.modules, "androguard.core.dex", dex_mod)
    monkeypatch.setattr(android_apk, "_quiet", lambda: None)
    return active


def _patch_unpack_tempdir(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """`apk_package.unpack` geçici dizinlerini yalnızca `tmp_path` altında oluşturur."""
    counter = 0

    def mkdtemp(prefix: str = "aegis-apks-") -> str:
        nonlocal counter
        counter += 1
        target = tmp_path / f"{prefix}{counter}"
        target.mkdir(parents=True, exist_ok=True)
        return str(target)

    monkeypatch.setattr(apk_package.tempfile, "mkdtemp", mkdtemp)
    monkeypatch.setattr(apk_package, "_unpacked", {})


# ---------------------------------------------------------------- ZIP güvenliği ve hata yolları
def test_missing_and_corrupt_zip_raise_unsafe_archive(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Olmayan, ZIP olmayan ya da yarım kalmış APK dosyaları `UnsafeArchive` ile reddedilir."""
    _install_fake_androguard(monkeypatch)
    analyzer = AndroidApkAnalyzer()

    with pytest.raises(UnsafeArchive, match="ZIP okunamadı"):
        analyzer.analyze(tmp_path / "yok.apk", StaticContext())

    plain = tmp_path / "bozuk.apk"
    plain.write_bytes(b"bu bir zip dosyasi degil")
    with pytest.raises(UnsafeArchive, match="ZIP okunamadı"):
        analyzer.analyze(plain, StaticContext())

    valid = _write_zip(tmp_path / "yarim.apk", {"AndroidManifest.xml": b"1234567890"})
    valid.write_bytes(valid.read_bytes()[:40])
    with pytest.raises(UnsafeArchive, match="ZIP okunamadı"):
        analyzer.analyze(valid, StaticContext())


@pytest.mark.parametrize(
    "bad_name",
    [
        "../disari.xml",
        "assets/../../disari.txt",
        r"..\windows_disari.txt",
        "/etc/passwd",
        r"\Windows\System32\x.dll",
        "C:/kotu.txt",
        r"C:\kotu.txt",
    ],
)
def test_zip_slip_and_unexpected_dangerous_entry_names_raise_unsafe_archive(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bad_name: str
) -> None:
    """Yol geçişi, kök yol veya sürücü harfi içeren ZIP girdileri açılmadan reddedilir."""
    _install_fake_androguard(monkeypatch)
    apk_path = _write_zip(tmp_path / "slip.apk", {bad_name: b"veri"})
    with pytest.raises(UnsafeArchive, match="yol geçişi"):
        AndroidApkAnalyzer().analyze(apk_path, StaticContext())


def test_too_many_zip_members_raises_unsafe_archive(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """20.000 üye sınırını aşan ZIP arşivi `UnsafeArchive` hatasıyla reddedilir."""
    _install_fake_androguard(monkeypatch)
    apk_path = tmp_path / "kalabalik.apk"
    with zipfile.ZipFile(apk_path, "w", zipfile.ZIP_STORED) as archive:
        for i in range(20_001):
            archive.writestr(zipfile.ZipInfo(f"f{i}", date_time=(2026, 1, 1, 0, 0, 0)), b"")
    with pytest.raises(UnsafeArchive, match="20001 üye"):
        AndroidApkAnalyzer().analyze(apk_path, StaticContext())


def test_huge_uncompressed_zip_and_duplicate_entries_enforce_2gib_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """2 GiB sınırını aşan tekli veya yinelenen ZIP girdileri reddedilir; tam 2 GiB kabul edilir."""
    _install_fake_androguard(monkeypatch)
    analyzer = AndroidApkAnalyzer()

    over = _write_zip(tmp_path / "bomba.apk", {"assets/b.txt": b"x"})
    _patch_zip_uncompressed_size(over, _TWO_GIB + 1)
    with pytest.raises(UnsafeArchive, match="2048 MB sınırını aşıyor"):
        analyzer.analyze(over, StaticContext())

    dup = _write_zip(tmp_path / "cift.apk", [("assets/d.txt", b"x"), ("assets/d.txt", b"y")])
    _patch_zip_uncompressed_size(dup, 1024**3 + 1)
    with pytest.raises(UnsafeArchive, match="2048 MB sınırını aşıyor"):
        analyzer.analyze(dup, StaticContext())

    exact = _write_zip(tmp_path / "sinir.apk", {"other.bin": b"\x00"})
    _patch_zip_uncompressed_size(exact, _TWO_GIB)
    result = analyzer.analyze(exact, StaticContext())
    assert result.stats["unpacked_bytes"] == _TWO_GIB


def test_empty_directory_raises_config_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """İçinde `.apk` bulunmayan klasör verildiğinde `ConfigError` yükselir."""
    _install_fake_androguard(monkeypatch)
    empty_dir = tmp_path / "bos_klasor"
    empty_dir.mkdir()
    with pytest.raises(ConfigError, match=r"klasörde \.apk yok"):
        AndroidApkAnalyzer().analyze(empty_dir, StaticContext())


def test_apk_init_failure_and_invalid_apk_raise_config_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """APK çözümleyici hata verirse veya paket geçersizse `ConfigError` yükselir."""
    apk_path = _write_zip(tmp_path / "a.apk", {"AndroidManifest.xml": b"x"})

    _install_fake_androguard(monkeypatch, FakeAPKConfig(init_error=ValueError("bozuk axml")))
    with pytest.raises(ConfigError, match="APK okunamadı: ValueError: bozuk axml"):
        AndroidApkAnalyzer().analyze(apk_path, StaticContext())

    _install_fake_androguard(monkeypatch, FakeAPKConfig(valid=False))
    with pytest.raises(ConfigError, match="geçerli bir APK değil"):
        AndroidApkAnalyzer().analyze(apk_path, StaticContext())


def test_real_androguard_rejects_empty_and_corrupt_manifest_zip(tmp_path: Path) -> None:
    """Gerçek androguard manifestsiz veya bozuk manifestli ZIP paketini `ConfigError` ile reddeder."""
    pytest.importorskip("androguard.core.apk")
    analyzer = AndroidApkAnalyzer()

    no_manifest = _write_zip(tmp_path / "manifestsiz.apk", {"assets/not.txt": b"merhaba"})
    with pytest.raises(ConfigError, match=r"geçerli bir APK değil|APK okunamadı"):
        analyzer.analyze(no_manifest, StaticContext())

    bad_manifest = _write_zip(tmp_path / "bozuk_manifest.apk", {"AndroidManifest.xml": b"not-axml"})
    with pytest.raises(ConfigError, match=r"geçerli bir APK değil|APK okunamadı"):
        analyzer.analyze(bad_manifest, StaticContext())


# ---------------------------------------------------------------- assets, raw, boyut ve kaynaklar
def test_safe_unusual_entry_names_and_non_utf8_assets_are_scanned(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Güvenli alışılmadık adlar ve geçersiz UTF-8 içeren asset/raw taranır; diğerleri atlanır."""
    _install_fake_androguard(monkeypatch)
    apk_path = _write_zip(
        tmp_path / "adlar.apk",
        [
            ("assets/", b""),
            ("assets/ayar..v2.json", f'{{"k": "{_AWS_KEY_1}"}}'.encode()),
            ("res/raw/türkçe ayar (1).txt", b"\xff\xfe token=" + _AWS_KEY_2.encode("ascii")),
            ("assets_baska/gizli.txt", _AWS_KEY_3.encode("ascii")),
            ("res/raw_baska/gizli.txt", _AWS_KEY_3.encode("ascii")),
            ("META-INF/gizli.txt", _AWS_KEY_3.encode("ascii")),
        ],
    )
    result = AndroidApkAnalyzer().analyze(apk_path, StaticContext())
    aws_files = {f.location.file for f in result.findings if f.candidate.rule_id == "STATIC-SECRET-AWS"}
    assert aws_files == {"assets/ayar..v2.json", "res/raw/türkçe ayar (1).txt"}


def test_asset_size_limit_and_binary_nul_filtering(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """1 MiB sınırı ve ilk 4096 bayttaki NUL denetimi sır taramasını sınırlar."""
    _install_fake_androguard(monkeypatch)
    exact_1mib = b"a" * (_ONE_MIB - len(_AWS_KEY_1) - 1) + b" " + _AWS_KEY_1.encode("ascii")
    over_1mib = b"b" * (_ONE_MIB - len(_AWS_KEY_2)) + b" " + _AWS_KEY_2.encode("ascii")
    binary_early_nul = b"\x89PNG\x00 " + _AWS_KEY_3.encode("ascii")
    late_nul = b"c" * 4096 + b"\x00 " + _AWS_KEY_4.encode("ascii")

    apk_path = _write_zip(
        tmp_path / "sinirlar.apk",
        {
            "assets/tam_1mb.txt": exact_1mib,
            "assets/buyuk.txt": over_1mib,
            "assets/ikili.bin": binary_early_nul,
            "res/raw/gec_nul.txt": late_nul,
        },
    )
    result = AndroidApkAnalyzer().analyze(apk_path, StaticContext())
    aws_files = {f.location.file for f in result.findings if f.candidate.rule_id == "STATIC-SECRET-AWS"}
    assert aws_files == {"assets/tam_1mb.txt", "res/raw/gec_nul.txt"}


def test_asset_total_bytes_budget_stops_after_32_mib() -> None:
    """Toplam metin tarama bütçesi 32 MiB'ı aşınca sonraki assets/raw dosyaları atlanır."""
    filler = b"x" * _ONE_MIB

    class MemoryAPK:
        def get_android_resources(self) -> None:
            return None

        def get_file(self, name: str) -> bytes:
            return _AWS_KEY_1.encode("ascii") if name == "assets/son.txt" else filler

    files = [*(f"assets/p{i:02d}.txt" for i in range(32)), "assets/son.txt"]
    yielded = list(android_apk._Resources(MemoryAPK()).secret_sources(files))
    assert len(yielded) == 32
    assert all(s.file != "assets/son.txt" for s in yielded)


def test_corrupt_asset_entry_is_skipped_while_other_assets_scan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """CRC hatası olan bir asset girdisi atlanır; diğer okunabilir asset'ler taranmaya devam eder."""
    _install_fake_androguard(monkeypatch)
    corrupt_payload = b"BOZUK-ASSET-VERISI-1234567890"
    apk_path = _write_zip(
        tmp_path / "bozuk_asset.apk",
        {"assets/bozuk.txt": corrupt_payload, "assets/saglam.txt": _AWS_KEY_1.encode("ascii")},
        compress=zipfile.ZIP_STORED,
    )
    _corrupt_stored_entry(apk_path, corrupt_payload)

    result = AndroidApkAnalyzer().analyze(apk_path, StaticContext())
    aws_files = [f.location.file for f in result.findings if f.candidate.rule_id == "STATIC-SECRET-AWS"]
    assert aws_files == ["assets/saglam.txt"]


def test_string_resources_skip_public_backup_key_and_survive_corrupt_arsc(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`backup_api_key` sır sayılmaz, bozuk strings XML'i ve bozuk ARSC analizi durdurmaz."""
    arsc = FakeARSC(
        strings_by_pkg={
            "com.ornek.bozuk": "<resources><string>kapanmamis",
            "com.ornek.uyg": (
                f'<resources><string name="backup_api_key">{_AWS_KEY_1}</string>'
                f'<string name="bos"></string>'
                f'<string name="gizli_anahtar">{_AWS_KEY_2}</string></resources>'
            ),
        }
    )
    _install_fake_androguard(monkeypatch, FakeAPKConfig(arsc=arsc))
    apk_path = _write_zip(tmp_path / "arsc.apk", {"AndroidManifest.xml": b"x"})

    result = AndroidApkAnalyzer().analyze(apk_path, StaticContext())
    aws = [f for f in result.findings if f.candidate.rule_id == "STATIC-SECRET-AWS"]
    assert [(f.location.file, f.location.element) for f in aws] == [
        ("res/values/strings.xml", "string gizli_anahtar")
    ]
    assert _AWS_KEY_2 not in aws[0].location.excerpt
    assert _AWS_KEY_2 not in aws[0].candidate.description

    failing_cfg = FakeAPKConfig(arsc=RuntimeError("bozuk arsc"))
    _install_fake_androguard(monkeypatch, failing_cfg)
    result_broken = AndroidApkAnalyzer().analyze(apk_path, StaticContext())
    assert result_broken.complete
    assert failing_cfg.arsc_calls == 1


def test_resource_value_resolution_handles_unique_varying_and_invalid_refs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Tek değerli kaynak çözülür; dile/yapılandırmaya göre değişen ve geçersiz referanslar ham kalır."""
    arsc = FakeARSC(
        configs={
            0x7F130001: [("default", "com.ornek.tek"), ("tr", "com.ornek.tek")],
            0x7F130002: [("default", "com.ornek.en"), ("tr", "com.ornek.tr")],
        }
    )
    body = (
        '<provider android:name=".Tek" android:exported="true" android:authorities="@7F130001"/>'
        '<provider android:name=".Degisken" android:exported="true" android:authorities="@7F130002"/>'
        '<provider android:name=".Gecersiz" android:exported="true" android:authorities="@string/yok"/>'
    )
    cfg = FakeAPKConfig(manifest=_manifest_xml(app_body=body), arsc=arsc)
    _install_fake_androguard(monkeypatch, cfg)
    apk_path = _write_zip(tmp_path / "refs.apk", {"AndroidManifest.xml": b"x"})

    result = AndroidApkAnalyzer().analyze(apk_path, StaticContext())
    authorities = {c.name: c.authorities for c in result.hints.exported_components}
    assert authorities == {
        "com.ornek.uyg.Tek": ("com.ornek.tek",),
        "com.ornek.uyg.Degisken": ("@7F130002",),
        "com.ornek.uyg.Gecersiz": ("@string/yok",),
    }


# ---------------------------------------------------------------- NSC, sertifikalar, sınırlamalar ve hostlar
@pytest.mark.parametrize(
    ("nsc_ref", "arsc_configs", "zip_path"),
    [
        ("@xml/nsc", {}, "res/xml/nsc.xml"),
        ("@7F140001", {0x7F140001: [("default", "res/aB.xml")]}, "res/aB.xml"),
    ],
)
def test_nsc_resolved_by_name_and_hex_id_uses_analyzer_date(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    nsc_ref: str,
    arsc_configs: dict[int, list[tuple[str, Any]]],
    zip_path: str,
) -> None:
    """NSC `@xml/ad` ve onaltılık kimlikten çözülür; pin son tarihi `today` ile karşılaştırılır."""
    nsc_xml = (
        b"<network-security-config>"
        b"<domain-config><domain>api.ornek.test</domain>"
        b'<pin-set expiration="2026-06-01"><pin digest="SHA-256">abc</pin></pin-set>'
        b"</domain-config></network-security-config>"
    )
    manifest = _manifest_xml(
        app_attrs=f'android:allowBackup="false" android:networkSecurityConfig="{nsc_ref}"'
    )
    cfg = FakeAPKConfig(manifest=manifest, arsc=FakeARSC(configs=arsc_configs))
    _install_fake_androguard(monkeypatch, cfg)
    apk_path = _write_zip(tmp_path / "nsc.apk", {zip_path: nsc_xml})

    expired = AndroidApkAnalyzer(today=dt.date(2026, 6, 2)).analyze(apk_path, StaticContext())
    assert "STATIC-AND-NSC-004-EXPIRED" in {f.candidate.rule_id for f in expired.findings}
    assert expired.hints.network_security["file"] == zip_path
    assert expired.hints.network_security["pinned_domains"] == ["api.ornek.test"]

    valid = AndroidApkAnalyzer(today=dt.date(2026, 6, 1)).analyze(apk_path, StaticContext())
    assert "STATIC-AND-NSC-004" in {f.candidate.rule_id for f in valid.findings}


def test_unresolvable_or_corrupt_nsc_records_limitation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Eksik ya da bozuk XML içeren NSC analizi durdurmaz ve sınırlama olarak bildirilir."""
    manifest = _manifest_xml(app_attrs='android:allowBackup="false" android:networkSecurityConfig="@xml/yok"')
    _install_fake_androguard(monkeypatch, FakeAPKConfig(manifest=manifest))
    apk_path = _write_zip(tmp_path / "nsc_missing.apk", {"res/xml/baska.xml": b"<x/>"})
    res_missing = AndroidApkAnalyzer().analyze(apk_path, StaticContext())
    assert any("Ağ güvenlik yapılandırması (@xml/yok) çözülemedi" in lim for lim in res_missing.limitations)

    manifest_bad = _manifest_xml(
        app_attrs='android:allowBackup="false" android:networkSecurityConfig="@xml/bozuk"'
    )
    _install_fake_androguard(monkeypatch, FakeAPKConfig(manifest=manifest_bad))
    apk_bad = _write_zip(tmp_path / "nsc_corrupt.apk", {"res/xml/bozuk.xml": b"<kapanmamis"})
    res_bad = AndroidApkAnalyzer().analyze(apk_bad, StaticContext())
    assert any("Ağ güvenlik yapılandırması (@xml/bozuk) çözülemedi" in lim for lim in res_bad.limitations)


def test_corrupt_certificates_are_handled_gracefully(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Bozuk sertifika bloğu veya bozuk tek sertifika istisna fırlatmaz; sağlam sertifika okunur."""
    apk_path = _write_zip(tmp_path / "cert.apk", {"AndroidManifest.xml": b"x"})

    _install_fake_androguard(monkeypatch, FakeAPKConfig(certs=RuntimeError("bozuk imza")))
    res_err = AndroidApkAnalyzer().analyze(apk_path, StaticContext())
    assert "STATIC-AND-SIG-002" not in {f.candidate.rule_id for f in res_err.findings}

    mixed = [BrokenCert(), FakeCert(FakeSubject("CN=Android Debug, O=Android"))]
    _install_fake_androguard(monkeypatch, FakeAPKConfig(certs=mixed))
    res_mixed = AndroidApkAnalyzer().analyze(apk_path, StaticContext())
    assert "STATIC-AND-SIG-002" in {f.candidate.rule_id for f in res_mixed.findings}


def test_disabled_and_ambiguous_components_are_truncated_in_limitations(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """10'dan fazla kapalı veya belirsiz exported bileşen sınırlamalarda `…` ile kısaltılır."""
    disabled = "".join(
        f'<activity android:name=".Off{i:02d}" android:exported="true" android:enabled="false"/>'
        for i in range(12)
    )
    ambiguous = "".join(
        f'<service android:name=".Amb{i:02d}"><intent-filter>'
        '<action android:name="com.ornek.ACT"/></intent-filter></service>'
        for i in range(12)
    )
    cfg = FakeAPKConfig(manifest=_manifest_xml(app_body=disabled + ambiguous, target_sdk=33), target_sdk="33")
    _install_fake_androguard(monkeypatch, cfg)
    apk_path = _write_zip(tmp_path / "lim.apk", {"AndroidManifest.xml": b"x"})

    result = AndroidApkAnalyzer().analyze(apk_path, StaticContext())
    off_note = next(lim for lim in result.limitations if "kapalı olduğu için" in lim)
    amb_note = next(lim for lim in result.limitations if "Exported durumu belirlenemeyen" in lim)
    assert off_note.endswith(" …")
    assert "Off10" not in off_note
    assert amb_note.endswith(" …")
    assert "Amb10" not in amb_note


def test_candidate_hosts_filters_noise_and_caps_urls_at_500(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Gürültü alan adları ve bozuk URL'ler ayıklanır; `urls_in_code` 500 ile sınırlanır."""
    lines = [
        "https://API.Ornek.Test:8443/v1",
        "http://myexample.com/ok",
        "https://schemas.android.com/apk/res/android",
        "https://sub.example.com/ignore",
        "http://localhost:8080/local",
        "http://intranet/tekparca",
        "http://[bozuk/url",
        *(f"https://api.ornek.test/p/{i:03d}" for i in range(520)),
    ]
    _install_fake_androguard(monkeypatch)
    apk_path = _write_zip(tmp_path / "urls.apk", {"assets/urls.txt": "\n".join(lines).encode("utf-8")})

    result = AndroidApkAnalyzer().analyze(apk_path, StaticContext())
    assert result.hints.candidate_hosts == ("api.ornek.test", "myexample.com")
    assert len(result.hints.urls_in_code) == 500


def test_manifest_depth_populates_app_info_stats_and_sorted_findings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`manifest` derinliğinde `AppInfo`, istatistikler, sınırlama ve deterministik sıralama oluşur."""
    manifest = _manifest_xml(
        app_attrs='android:allowBackup="true" android:usesCleartextTraffic="true"',
        app_body='<activity android:name=".MainActivity" android:exported="true"/>',
    )
    cfg = FakeAPKConfig(
        manifest=manifest,
        version_name="2.5.0",
        version_code="25",
        main_activity="com.ornek.uyg.MainActivity",
        v1=True,
        v2=False,
    )
    _install_fake_androguard(monkeypatch, cfg)
    apk_path = _write_zip(tmp_path / "meta.apk", {"AndroidManifest.xml": b"1234", "assets/a.txt": b"123456"})

    result = AndroidApkAnalyzer().analyze(apk_path, StaticContext())
    assert result.complete
    assert result.depth == "manifest"
    assert result.app.app_id == "com.ornek.uyg"
    assert result.app.version_name == "2.5.0"
    assert result.app.version_code == "25"
    assert result.app.launcher_entry == "com.ornek.uyg.MainActivity"
    assert result.app.debuggable is False
    assert result.stats["files"] == 2
    assert result.stats["unpacked_bytes"] == 10
    assert result.stats["dex"] == 0
    assert result.stats["methods"] == 0
    assert any("Derinlik `manifest`" in lim for lim in result.limitations)

    assert len(result.findings) == 4
    keys = [(f.candidate.rule_id, f.location.file, f.location.element) for f in result.findings]
    assert keys == sorted(keys)


# ---------------------------------------------------------------- parçalı APK ve .aab
def test_split_apks_archive_checks_page_size_on_parts_and_notes_limitation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`.apks` paketinde temel APK incelenir, diğer parçalarda 16 KB sayfa denetimi çalışır."""
    _install_fake_androguard(monkeypatch)
    _patch_unpack_tempdir(monkeypatch, tmp_path)

    base = _write_zip(tmp_path / "base_src.apk", {"AndroidManifest.xml": b"x"})
    arm64 = _write_zip(tmp_path / "arm64_src.apk", {"lib/arm64-v8a/libeski.so": _elf64_load(4096)})
    apks = _write_zip(
        tmp_path / "paket.apks",
        {"base.apk": base.read_bytes(), "config.arm64_v8a.apk": arm64.read_bytes()},
    )

    result = AndroidApkAnalyzer().analyze(apks, StaticContext())
    rules = {f.candidate.rule_id for f in result.findings}
    assert "STATIC-AND-NATIVE-002" in rules
    assert any("diğer 1 parça" in lim for lim in result.limitations)


def test_aab_bundle_skips_signature_and_zip_offset_checks_but_flags_debuggable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`.aab` paketinde imza ve ZIP konum denetimi atlanır, ancak `debuggable=true` raporlanır."""
    manifest = _manifest_xml(app_attrs='android:allowBackup="false" android:debuggable="true"')
    debug_cert = [FakeCert(FakeSubject("CN=Android Debug, O=Android"))]
    _install_fake_androguard(
        monkeypatch, FakeAPKConfig(manifest=manifest, v1=True, v2=False, certs=debug_cert)
    )
    _patch_unpack_tempdir(monkeypatch, tmp_path)

    # Sıkıştırılmamış ama 16 KB sınırında olmayan (offset < 16384) 16 KB hizalı ELF:
    universal = _write_zip(
        tmp_path / "universal_src.apk",
        {"lib/arm64-v8a/libok.so": _elf64_load(16 * 1024)},
        compress=zipfile.ZIP_STORED,
    )

    def fake_build_apks(_bundle: Path, out: Path) -> None:
        _write_zip(out, {"toc.pb": b"", "universal.apk": universal.read_bytes()})

    monkeypatch.setattr(apk_package, "_build_apks", fake_build_apks)
    bundle = _write_zip(tmp_path / "uyg.aab", {"base/manifest/AndroidManifest.xml": b"x"})

    result = AndroidApkAnalyzer().analyze(bundle, StaticContext())
    rules = {f.candidate.rule_id for f in result.findings}
    assert "STATIC-AND-001" in rules
    assert "STATIC-AND-SIG-001" not in rules
    assert "STATIC-AND-SIG-002" not in rules
    assert "STATIC-AND-NATIVE-002" not in rules
    assert any("App Bundle (.aab) mağaza imzası taşımaz" in lim for lim in result.limitations)


# ---------------------------------------------------------------- kod geçişi ve DEX okuma
def test_dex_methods_filters_ignored_packages_and_skips_broken_methods(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`dex_methods` yok sayılan paketleri ve komutları okunamayan metotları atlar."""
    classes = [
        FakeClass(
            "Landroidx/core/Skip;",
            [FakeMethod("f", "()V", [FakeInstr("return-void", "")])],
        ),
        FakeClass(
            "Lcom/ornek/App;",
            [
                FakeMethod("bozuk", "()V", RuntimeError("bozuk bytecode")),
                FakeMethod("saglam", "(I)V", [FakeInstr("const/4", "v0, 1"), FakeInstr("return-void", "")]),
            ],
            interfaces=None,
            superclass=None,
        ),
    ]
    _install_fake_androguard(monkeypatch, dex_factory=lambda _data: FakeDEX(classes))

    methods = list(dex_methods(b"dex", "classes2.dex", ("androidx.",)))
    assert len(methods) == 1
    method = methods[0]
    assert method.cls == "Lcom/ornek/App;"
    assert method.name == "saglam"
    assert method.dex == "classes2.dex"
    assert method.interfaces == ()
    assert method.superclass == ""
    assert method.instrs == (Instr("const/4", "v0, 1"), Instr("return-void", ""))


def test_code_payload_filters_short_strings_and_serializes_hints() -> None:
    """`code_payload` 8 karakterden kısa sabitleri sır kaynağına almaz, ipuçlarını toplar."""
    method = MethodIR(
        cls="Lcom/ornek/NotesProvider;",
        name="init",
        descriptor="()V",
        dex="classes.dex",
        instrs=(
            Instr("const-string", 'v0, "kisa7ch"'),
            Instr("const-string", f'v1, "{_AWS_KEY_1}"'),
            Instr("const-string", 'v2, "https://dex.ornek.test/api"'),
            Instr("const-string", 'v3, "com.ornek.notes"'),
            Instr("const-string", 'v4, "items/#"'),
            Instr("invoke-virtual", f"v5, v3, v4, v6, {_ADD_URI}"),
            Instr("const-string", 'v7, "gizli-girdi"'),
            Instr("invoke-virtual", "v8, v7, Ljava/lang/String;->equals(Ljava/lang/Object;)Z"),
        ),
    )
    payload = code_payload([method])
    assert payload["methods"] == 1
    assert [s[2] for s in payload["sources"]] == [
        _AWS_KEY_1,
        "https://dex.ornek.test/api",
        "com.ornek.notes",
        "gizli-girdi",
    ]
    assert payload["urls"] == ["https://dex.ornek.test/api"]
    assert payload["paths"] == {"com.ornek.NotesProvider": ["items/#"], "com.ornek.notes": ["items/#"]}
    assert [c["value"] for c in payload["constants"]] == ["gizli-girdi"]


def test_code_worker_streams_dex_results_and_reports_corrupt_dex_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`_code_worker` her DEX sonucunu ayrı gönderir; bozuk DEX'te hata bildirip kanalı kapatır."""
    good_class = FakeClass("Lcom/ornek/Ok;", [FakeMethod("m", "()V", [FakeInstr("return-void", "")])])

    def dex_factory(data: bytes) -> FakeDEX:
        if data == b"BAD":
            raise ValueError("bozuk dex basligi")
        return FakeDEX([good_class])

    apk_path = _write_zip(tmp_path / "multi.apk", {"classes.dex": b"OK", "classes2.dex": b"BAD"})
    _install_fake_androguard(
        monkeypatch, FakeAPKConfig(dex_names=["classes.dex", "classes2.dex"]), dex_factory=dex_factory
    )

    conn = FakeConnection()
    android_apk._code_worker(str(apk_path), (), cast(Any, conn))
    assert conn.closed
    assert conn.messages[0] == ("names", ["classes.dex", "classes2.dex"])
    assert conn.messages[1][0] == "dex"
    assert conn.messages[1][1] == "classes.dex"
    assert conn.messages[2] == ("error", "ValueError: bozuk dex basligi")
    assert all(msg[0] != "done" for msg in conn.messages)

    ok_path = _write_zip(tmp_path / "ok.apk", {"classes.dex": b"OK"})
    _install_fake_androguard(monkeypatch, FakeAPKConfig(dex_names=["classes.dex"]), dex_factory=dex_factory)
    ok_conn = FakeConnection()
    android_apk._code_worker(str(ok_path), (), cast(Any, ok_conn))
    assert ok_conn.closed
    assert [msg[0] for msg in ok_conn.messages] == ["names", "dex", "done"]


def test_full_depth_merges_code_hints_constants_and_timeout_limitation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`full` derinlik kod ipuçlarını birleştirir, sırları sözlükten çıkarır ve zaman aşımını bildirir."""
    manifest = _manifest_xml(
        app_body=(
            '<activity android:name=".Main" android:exported="true"/>'
            '<provider android:name=".NotesProvider" android:exported="true" '
            'android:authorities="com.ornek.auth"/>'
        )
    )
    _install_fake_androguard(monkeypatch, FakeAPKConfig(manifest=manifest))
    apk_path = _write_zip(
        tmp_path / "full.apk",
        {"lib/arm64-v8a/libapp.so": _elf64_rodata("ortak", "yerel")},
    )

    m_activity = MethodIR(
        cls="Lcom/ornek/uyg/Main;",
        name="onCreate",
        descriptor="()V",
        dex="classes.dex",
        instrs=(
            Instr("const-string", 'v1, "user_id"'),
            Instr("invoke-virtual", f"v0, v1, {_GET_STRING_EXTRA}"),
            Instr("const-string", f'v2, "{_AWS_KEY_1}"'),
            Instr("invoke-virtual", "v0, v2, Ljava/lang/String;->equals(Ljava/lang/Object;)Z"),
            Instr("const-string", 'v3, "ortak"'),
            Instr("invoke-virtual", "v0, v3, Ljava/lang/String;->equals(Ljava/lang/Object;)Z"),
            Instr("const-string", 'v4, "not-provider"'),
            Instr("invoke-virtual", f"v5, v6, v4, v7, {_ADD_URI}"),
        ),
    )
    m_provider = MethodIR(
        cls="Lcom/ornek/uyg/NotesProvider;",
        name="init",
        descriptor="()V",
        dex="classes2.dex",
        instrs=(
            Instr("const-string", 'v2, "notes/#"'),
            Instr("invoke-virtual", f"v0, v1, v2, v3, {_ADD_URI}"),
        ),
    )
    m_helper = MethodIR(
        cls="Lcom/ornek/uyg/UriHelper;",
        name="register",
        descriptor="()V",
        dex="classes2.dex",
        instrs=(
            Instr("const-string", 'v1, "com.ornek.auth"'),
            Instr("const-string", 'v2, "by-auth"'),
            Instr("invoke-virtual", f"v0, v1, v2, v3, {_ADD_URI}"),
        ),
    )

    code_res = android_apk._CodeResult()
    code_res.names = [f"classes{i}.dex" for i in range(1, 9)]
    android_apk._merge(code_res, "classes1.dex", code_payload([m_activity]))
    android_apk._merge(code_res, "classes2.dex", code_payload([m_provider, m_helper]))
    code_res.complete = False  # 6 DEX kaldı → "…" ile kısaltılmalı

    monkeypatch.setattr(android_apk, "_run_code_pass", lambda _a, _i, _t: code_res)
    result = AndroidApkAnalyzer().analyze(
        apk_path, StaticContext(StaticSection(depth="full", timeout_s=15.0))
    )

    assert not result.complete
    assert result.stats["dex"] == 2
    assert result.stats["methods"] == 3
    assert "STATIC-SECRET-AWS" in {f.candidate.rule_id for f in result.findings}

    comps = {c.name: c for c in result.hints.exported_components}
    assert comps["com.ornek.uyg.Main"].extra_keys == ("user_id",)
    assert comps["com.ornek.uyg.Main"].provider_paths == ()
    assert comps["com.ornek.uyg.NotesProvider"].provider_paths == ("by-auth", "notes/#")

    consts = {c.value: c.source for c in result.hints.input_constants}
    assert consts["ortak"] == "dex"
    assert consts["yerel"] == "native"
    assert _AWS_KEY_1 not in consts

    timeout_note = next(lim for lim in result.limitations if "zaman sınırını aştı" in lim)
    assert "2/8 DEX dosyası incelendi" in timeout_note
    assert "…" in timeout_note


# ---------------------------------------------------------------- ürün hataları
def test_corrupt_native_library_entry_does_not_crash_analysis(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """CRC hatası olan `.so` girdisi tüm statik analizi çökertmeden atlanmalıdır."""
    _install_fake_androguard(monkeypatch)
    corrupt_so = b"BOZUK-NATIVE-SO-ICERIGI-1234567890"
    apk_path = _write_zip(
        tmp_path / "bozuk_so.apk",
        {"lib/arm64-v8a/libapp.so": corrupt_so},
        compress=zipfile.ZIP_STORED,
    )
    _corrupt_stored_entry(apk_path, corrupt_so)

    result = AndroidApkAnalyzer().analyze(apk_path, StaticContext())
    assert result.app.app_id == "com.ornek.uyg"
    assert any("Okunamayan native kütüphaneler" in lim and "libapp.so" in lim for lim in result.limitations)


def test_valid_native_library_does_not_record_unreadable_limitation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Sağlam `.so` girdisi okunduğunda okunamayan native kütüphane sınırlaması yazılmaz."""
    _install_fake_androguard(monkeypatch)
    apk_path = _write_zip(
        tmp_path / "saglam_so.apk",
        {"lib/arm64-v8a/libapp.so": _elf64_rodata("yerel")},
    )

    result = AndroidApkAnalyzer().analyze(apk_path, StaticContext())
    assert result.app.app_id == "com.ornek.uyg"
    assert any(c.value == "yerel" and c.source == "native" for c in result.hints.input_constants)
    assert not any("Okunamayan native kütüphaneler" in lim for lim in result.limitations)


def test_full_depth_code_error_does_not_report_timeout_limitation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Kod analizi hatayla bittiğinde zaman aşımı sınırlaması değil yalnız kod hatası raporlanmalıdır."""
    _install_fake_androguard(monkeypatch)
    apk_path = _write_zip(tmp_path / "kod_hata.apk", {"AndroidManifest.xml": b"x"})

    failed = android_apk._CodeResult()
    failed.names = ["classes.dex"]
    failed.complete = False
    failed.error = "ValueError: bozuk dex"

    monkeypatch.setattr(android_apk, "_run_code_pass", lambda _a, _i, _t: failed)
    result = AndroidApkAnalyzer().analyze(apk_path, StaticContext(StaticSection(depth="full")))

    assert not result.complete
    assert any("hatayla durdu (ValueError: bozuk dex)" in lim for lim in result.limitations)
    assert not any("zaman sınırını aştı" in lim for lim in result.limitations)
