"""Gerçek uygulama turunun indirmesi: listedeki adres kullanılır, özeti tutmayan dosya silinir."""

import hashlib
import importlib.util
from pathlib import Path
from types import ModuleType

import pytest

DIZIN = Path(__file__).parents[3] / "scripts" / "ci" / "gercek"


@pytest.fixture
def indir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    spec = importlib.util.spec_from_file_location("gercek_indir", DIZIN / "indir.py")
    assert spec is not None
    assert spec.loader is not None
    modul = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modul)
    liste = tmp_path / "liste.yaml"
    ozet = hashlib.sha256(b"apk").hexdigest()
    liste.write_text(
        "uygulamalar:\n"
        f"  github: {{paket: a.b, surum_kodu: 1, adres: 'https://github.com/a/b.apk', sha256: {ozet}}}\n"
        f"  fdroid: {{paket: c.d, surum_kodu: 2, sha256: {ozet}}}\n"
        "  bozuk: {paket: e.f, surum_kodu: 3, sha256: '00'}\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(modul, "LISTE", liste)
    return modul


@pytest.mark.parametrize(
    ("uygulama", "adres"),
    [("github", "https://github.com/a/b.apk"), ("fdroid", "https://f-droid.org/repo/c.d_2.apk")],
)
def test_download_uses_listed_address(
    indir: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, uygulama: str, adres: str
) -> None:
    istenen: list[str] = []

    def yaz(kaynak: str, hedef: Path) -> None:
        istenen.append(kaynak)
        hedef.write_bytes(b"apk")

    monkeypatch.setattr(indir, "_yaz", yaz)
    apk, _ = indir.indir(uygulama, tmp_path)
    assert istenen == [adres]
    assert apk.read_bytes() == b"apk"


def test_wrong_hash_is_rejected(indir: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(indir, "_yaz", lambda _, hedef: hedef.write_bytes(b"baska"))
    with pytest.raises(SystemExit, match="SHA-256"):
        indir.indir("bozuk", tmp_path)
    assert not (tmp_path / "e.f_3.apk").exists()
