"""Birden çok APK taşıyan paketlerin açılması (ADR 0053)."""

from __future__ import annotations

import subprocess
import zipfile
from pathlib import Path

import pytest

from aegis.core import apk_package as package
from aegis.core.errors import ConfigError


def archive(path: Path, members: dict[str, bytes]) -> Path:
    with zipfile.ZipFile(path, "w") as z:
        for name, data in members.items():
            z.writestr(name, data)
    return path


def names(folder: Path) -> list[str]:
    return [p.name for p in package.split_apks(folder)]


def test_bundletool_archive_uses_only_its_splits(tmp_path: Path) -> None:
    apks = archive(
        tmp_path / "a.apks",
        {
            "toc.pb": b"",
            "splits/base-master.apk": b"1",
            "splits/base-x86_64.apk": b"2",
            "splits/instant-base-master.apk": b"3",
            "standalones/standalone-x86.apk": b"4",
        },
    )
    folder = package.unpack(apks)
    assert names(folder) == ["base-master.apk", "base-x86_64.apk"]
    assert package.unpack(apks) == folder  # süreç boyunca bir kez açılır
    assert (folder / "base-x86_64.apk").read_bytes() == b"2"


def test_changed_archive_is_unpacked_again(tmp_path: Path) -> None:
    first = package.unpack(archive(tmp_path / "a.apks", {"base.apk": b"1"}))
    second = package.unpack(archive(tmp_path / "a.apks", {"base.apk": b"22"}))
    assert first != second
    assert (second / "base.apk").read_bytes() == b"22"


def test_xapk_base_has_the_package_name_and_obb_is_noted(tmp_path: Path) -> None:
    xapk = archive(
        tmp_path / "oyun.XAPK",
        {
            "com.ornek.oyun.apk": b"x" * 9,
            "config.arm64_v8a.apk": b"x" * 99,
            "config.tr.apk": b"x",
            "manifest.json": b"{}",
            "Android/obb/com.ornek.oyun/main.1.com.ornek.oyun.obb": b"veri",
        },
    )
    folder = package.unpack(xapk)
    assert names(folder)[0] == "com.ornek.oyun.apk"  # en büyük dosya değil
    assert package.has_obb(folder)
    assert not list(folder.glob("*.obb"))


def test_plain_apk_and_folder_are_left_alone(tmp_path: Path) -> None:
    apk = archive(tmp_path / "a.apk", {"AndroidManifest.xml": b""})
    assert package.unpack(apk) == apk
    assert package.unpack(tmp_path) == tmp_path
    assert not package.has_obb(tmp_path)


@pytest.mark.parametrize(
    ("members", "message"),
    [
        ({"notlar.txt": b""}, "kurulabilir APK yok"),
        ({"ic/ice/base.apk": b""}, "kurulabilir APK yok"),
        ({"../../kotu.apk": b""}, "kurulabilir APK yok"),
        ({"toc.pb": b"", "splits/a/x.apk": b"", "splits/b/x.apk": b""}, "aynı adlı"),
    ],
)
def test_archives_that_cannot_be_installed(tmp_path: Path, members: dict[str, bytes], message: str) -> None:
    with pytest.raises(ConfigError, match=message):
        package.unpack(archive(tmp_path / "a.apks", members))
    assert not (tmp_path.parent / "kotu.apk").exists()


def test_encrypted_or_broken_archive_is_a_config_error(tmp_path: Path) -> None:
    broken = tmp_path / "a.apkm"
    broken.write_bytes(b"APKM sifreli")
    with pytest.raises(ConfigError, match="paket açılamadı"):
        package.unpack(broken)


def test_huge_archive_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(package, "MAX_TOTAL_BYTES", 10)
    with pytest.raises(ConfigError, match="çok büyük"):
        package.unpack(archive(tmp_path / "a.apks", {"base.apk": b"x" * 11}))


# ------------------------------------------------------------ .aab
@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / "ev"
    folder.mkdir()
    monkeypatch.setattr(Path, "home", staticmethod(lambda: folder))
    monkeypatch.delenv(package.BUNDLETOOL_ENV, raising=False)
    return folder


def test_bundle_without_bundletool_says_how_to_get_it(
    tmp_path: Path, home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(package.shutil, "which", lambda *a, **k: None)
    bundle = archive(tmp_path / "a.aab", {"base/manifest/AndroidManifest.xml": b""})
    with pytest.raises(ConfigError, match="AEGIS_BUNDLETOOL"):
        package.unpack(bundle)
    monkeypatch.setenv(package.BUNDLETOOL_ENV, str(tmp_path / "yok.jar"))
    with pytest.raises(ConfigError, match="dosya yok"):
        package.unpack(bundle)


def test_bundle_is_built_as_a_universal_apk(
    tmp_path: Path, home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[list[str]] = []

    def run(argv: list[str], failure: str) -> subprocess.CompletedProcess[str]:
        calls.append(argv)
        if "-genkeypair" in argv:
            Path(argv[argv.index("-keystore") + 1]).write_bytes(b"anahtar")
        else:
            out = Path(next(a for a in argv if a.startswith("--output=")).split("=", 1)[1])
            archive(out, {"toc.pb": b"", "universal.apk": b"apk"})
        return subprocess.CompletedProcess(argv, 0, "", "")

    jar = tmp_path / "bundletool.jar"
    jar.write_bytes(b"")
    monkeypatch.setenv(package.BUNDLETOOL_ENV, str(jar))
    monkeypatch.setattr(package.shutil, "which", lambda tool, **k: tool)
    monkeypatch.setattr(package, "_run", run)
    bundle = archive(tmp_path / "a.aab", {"base/manifest/AndroidManifest.xml": b""})
    folder = package.unpack(bundle)
    assert [p.name for p in folder.iterdir()] == ["universal.apk"]
    assert [c[1] for c in calls] == ["-genkeypair", "-jar"]
    assert f"--ks={home / '.aegis' / 'debug.keystore'}" in calls[1]
    package.unpack(archive(tmp_path / "b.aab", {"x": b""}))
    assert len(calls) == 3  # imza anahtarı bir kez üretilir


def test_failed_bundletool_shows_its_message(
    tmp_path: Path, home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (home / ".android").mkdir()
    (home / ".android" / "debug.keystore").write_bytes(b"")
    monkeypatch.setattr(package.shutil, "which", lambda tool, **k: tool)
    monkeypatch.setattr(
        package, "_run", lambda argv, failure: subprocess.CompletedProcess(argv, 1, "", "[BT] bozuk paket")
    )
    with pytest.raises(ConfigError, match="bozuk paket"):
        package.unpack(archive(tmp_path / "a.aab", {"x": b""}))
