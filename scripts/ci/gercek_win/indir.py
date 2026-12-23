"""W-Faz 9: Windows gerçek uygulama turu için paket indirici ve açıcı (ADR 0047 §1–2).

Kullanım: python scripts/ci/gercek_win/indir.py <uygulama> <dizin>

Çıktı (stdout ve varsa GITHUB_OUTPUT):
  klasor=<uygulama klasörü>
  exe=<exe adı>
  aumid=<varsa>
"""

from __future__ import annotations

import hashlib
import io
import os
import shutil
import subprocess
import sys
import time
import urllib.parse
import urllib.request
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any

import yaml

LISTE = Path(__file__).with_name("uygulamalar.yaml")
SEVEN_ZIP_VARSAYILAN = Path(r"C:\Program Files\7-Zip\7z.exe")
PARCA_BOYUTU = 1024 * 1024


@dataclass(frozen=True)
class HazirUygulama:
    klasor: Path
    exe: str
    aumid: str


def aumid_paket_adi(aumid: str) -> str:
    """AUMID'den Appx paket adını çıkarır (`!` öncesi, `_` öncesi)."""
    aile = aumid.split("!", 1)[0]
    return aile.rsplit("_", 1)[0]


def aumid_klasor_bul(aumid: str) -> Path:
    """Kurulu Appx paketinin InstallLocation klasörünü PowerShell ile bulur."""
    paket = aumid_paket_adi(aumid)
    sonuc = subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-Command",
            f"(Get-AppxPackage {paket}).InstallLocation",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    yol_metni = next((s.strip() for s in sonuc.stdout.splitlines() if s.strip()), "")
    if sonuc.returncode != 0 or not yol_metni:
        hata = sonuc.stderr.strip() or f"çıkış kodu {sonuc.returncode}"
        raise SystemExit(f"Appx paketi bulunamadı: {paket} ({hata})")
    return Path(yol_metni)


def msix_kur(paket: Path, bagimliliklar: list[Path]) -> None:
    """(W11) Paketi bağımlılıklarıyla kurar; yalnız tek kullanımlık CI koşucusunda çağrılır."""
    # `-DependencyPath`, paketin doğrudan kullanmadığı bir bağımlılık verilince bütün kurulumu reddeder; bu
    # yüzden tek tek kurulur. 0x80073D06: makinede daha yenisi var.
    komut = (
        "$ErrorActionPreference = 'Stop'; "
        "foreach ($b in ($env:AEGIS_BAGIMLILIK -split '\\|' | Where-Object { $_ })) { "
        "try { Add-AppxPackage -Path $b } "
        "catch { if ($_.Exception.Message -notmatch '0x80073D06') { throw } } }; "
        "Add-AppxPackage -Path $env:AEGIS_PAKET"
    )
    ortam = {k: v for k, v in os.environ.items() if k.upper() != "PSMODULEPATH"}
    ortam |= {"AEGIS_PAKET": str(paket), "AEGIS_BAGIMLILIK": "|".join(str(b) for b in bagimliliklar)}
    sonuc = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", komut],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=ortam,
        check=False,
    )
    if sonuc.returncode != 0:
        raise SystemExit(f"MSIX kurulamadı ({paket.name}): {sonuc.stderr.strip() or sonuc.stdout.strip()}")


def sha256_dosya(yol: Path) -> str:
    """Dosyanın SHA-256 özetini akışla hesaplar (tümünü belleğe almaz)."""
    ozet = hashlib.sha256()
    with yol.open("rb") as f:
        while parca := f.read(PARCA_BOYUTU):
            ozet.update(parca)
    return ozet.hexdigest()


def dosya_indir(adres: str, hedef: Path) -> None:
    """URL'den 3 denemeyle akış halinde indirir."""
    hedef.parent.mkdir(parents=True, exist_ok=True)
    # Files'ın sunucusu kütüphanenin varsayılan adını reddediyor; araç kendi adını söyler.
    istek = urllib.request.Request(adres, headers={"User-Agent": "aegis-gercek-tur/1.0"})
    for deneme in range(1, 4):
        try:
            with urllib.request.urlopen(istek, timeout=120) as yanit, hedef.open("wb") as f:
                while parca := yanit.read(PARCA_BOYUTU):
                    f.write(parca)
            return
        except OSError as hata:
            hedef.unlink(missing_ok=True)
            if deneme == 3:
                raise SystemExit(f"indirilemedi: {adres}: {hata}") from hata
            time.sleep(10 * deneme)


def _guvenli_zip_yolu(hedef_kok: Path, girdi_adi: str) -> Path:
    norm = girdi_adi.replace("\\", "/")
    if (
        norm.startswith("/")
        or PureWindowsPath(girdi_adi).drive
        or PureWindowsPath(girdi_adi).is_absolute()
        or ".." in PurePosixPath(norm).parts
    ):
        raise ValueError(f"zip içinde güvensiz yol geçişi girdisi: {girdi_adi!r}")
    hedef = (hedef_kok / norm).resolve()
    if hedef != hedef_kok and not hedef.is_relative_to(hedef_kok):
        raise ValueError(f"zip girdisi hedef dizin dışına çıkıyor: {girdi_adi!r}")
    return hedef


def zip_ac(arsiv: Path, hedef_dizin: Path) -> Path:
    """Zip arşivini yol geçişine karşı her girdiyi doğrulayarak açar."""
    hedef_dizin.mkdir(parents=True, exist_ok=True)
    hedef_kok = hedef_dizin.resolve()
    with zipfile.ZipFile(arsiv) as zf:
        girdiler = zf.infolist()
        hedefler = [(girdi, _guvenli_zip_yolu(hedef_kok, girdi.filename)) for girdi in girdiler]
        for girdi, hedef in hedefler:
            norm = girdi.filename.replace("\\", "/")
            if girdi.is_dir() or norm.endswith("/"):
                hedef.mkdir(parents=True, exist_ok=True)
            else:
                hedef.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(girdi) as kaynak, hedef.open("wb") as cikti:
                    shutil.copyfileobj(kaynak, cikti, PARCA_BOYUTU)
    return hedef_kok


def seven_zip_bul() -> str:
    """7z ikilisini PATH'te ya da standart Windows kurulum yolunda bulur."""
    bulunan = shutil.which("7z")
    if bulunan:
        return bulunan
    if SEVEN_ZIP_VARSAYILAN.is_file():
        return str(SEVEN_ZIP_VARSAYILAN)
    raise SystemExit(f"7z bulunamadı (PATH ve {SEVEN_ZIP_VARSAYILAN})")


def _ic_7z_sec(kok: Path) -> Path | None:
    """NSIS içinden çıkan `app-64.7z` (ya da x64 olan `app-*.7z`) arşivini seçer."""
    adaylar = [p for p in kok.rglob("*.7z") if p.is_file() and p.name.casefold().startswith("app-")]
    if not adaylar:
        return None

    def _oncelik(p: Path) -> tuple[int, str]:
        ad = p.name.casefold()
        if ad == "app-64.7z":
            return (0, str(p).casefold())
        if "64" in ad and "arm" not in ad:
            return (1, str(p).casefold())
        return (2, str(p).casefold())

    return min(adaylar, key=_oncelik)


def _calistir_7z(yedi_zip: str, arsiv: Path, cikis_dizini: Path) -> None:
    cikis_dizini.mkdir(parents=True, exist_ok=True)
    sonuc = subprocess.run(
        [yedi_zip, "x", "-y", f"-o{cikis_dizini}", str(arsiv)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if sonuc.returncode != 0:
        detay = (sonuc.stderr or sonuc.stdout).strip()
        raise SystemExit(f"7z açma başarısız ({arsiv.name}, çıkış {sonuc.returncode}): {detay}")


def nsis_ac(
    arsiv: Path,
    hedef_dizin: Path,
    *,
    calistir: Callable[[str, Path, Path], None] | None = None,
    yedi_zip: str | None = None,
) -> Path:
    """NSIS taşınabilir exe'yi ve içindeki `$PLUGINSDIR/app-64.7z` arşivini açar."""
    arac = yedi_zip or seven_zip_bul()
    ac = calistir or _calistir_7z
    ilk = hedef_dizin / "_nsis"
    ac(arac, arsiv, ilk)
    ic_arsiv = _ic_7z_sec(ilk)
    if ic_arsiv is None:
        return ilk.resolve()
    ikinci = hedef_dizin / "app"
    ac(arac, ic_arsiv, ikinci)
    return ikinci.resolve()


def agac_ozeti(kok: Path, en_cok_duzey: int = 3) -> str:
    """Hata tanısı için klasör ağacının ilk `en_cok_duzey` düzeyini metinleştirir."""
    satirlar: list[str] = []

    def _gez(dizin: Path, duzey: int) -> None:
        if duzey > en_cok_duzey:
            return
        try:
            cocuklar = sorted(dizin.iterdir(), key=lambda p: (not p.is_dir(), p.name.casefold()))
        except OSError:
            return
        for cocuk in cocuklar:
            son_ek = "/" if cocuk.is_dir() else ""
            satirlar.append(f"{'  ' * (duzey - 1)}{cocuk.name}{son_ek}")
            if cocuk.is_dir() and duzey < en_cok_duzey:
                _gez(cocuk, duzey + 1)

    _gez(kok, 1)
    return "\n".join(satirlar) or "(boş)"


def exe_bul(kok: Path, exe_adi: str) -> tuple[Path, str]:
    """Açılan ağaçta `exe_adi`'ni (büyük/küçük harf duyarsız) arar; ilk eşleşmenin klasörünü döner."""
    aranan = exe_adi.casefold()
    eslesenler = sorted(
        (p for p in kok.rglob("*") if p.is_file() and p.name.casefold() == aranan),
        key=lambda p: (len(p.relative_to(kok).parts), str(p).casefold()),
    )
    if eslesenler:
        ilk = eslesenler[0]
        return ilk.parent.resolve(), ilk.name
    ozet = agac_ozeti(kok, en_cok_duzey=3)
    print(f"Açılan ağaç (ilk 3 düzey) — {kok}:\n{ozet}", file=sys.stderr)
    raise SystemExit(f"exe bulunamadı: {exe_adi} ({kok} altında)\n{ozet}")


def _liste_oku(liste_yolu: Path) -> dict[str, dict[str, Any]]:
    veri = yaml.safe_load(liste_yolu.read_text(encoding="utf-8"))
    if not isinstance(veri, dict) or not isinstance(veri.get("uygulamalar"), dict):
        raise SystemExit(f"geçersiz liste dosyası: {liste_yolu}")
    return {str(k): v for k, v in veri["uygulamalar"].items()}


def _dogrulanmis_indir(
    kayit: dict[str, Any], dizin: Path, uygulama: str, al: Callable[[str, Path], None]
) -> Path:
    adres = str(kayit["adres"])
    beklenen_sha = str(kayit["sha256"]).lower()
    hedef = dizin / (urllib.parse.urlsplit(adres).path.rsplit("/", 1)[-1] or f"{uygulama}.bin")
    al(adres, hedef)
    gelen_sha = sha256_dosya(hedef)
    if gelen_sha != beklenen_sha:
        hedef.unlink(missing_ok=True)
        raise SystemExit(f"SHA-256 tutmuyor: {uygulama}: beklenen {beklenen_sha}, gelen {gelen_sha}")
    return hedef


def indir(
    uygulama: str,
    dizin: Path,
    *,
    liste_yolu: Path = LISTE,
    indirici: Callable[[str, Path], None] | None = None,
    appx_bul: Callable[[str], Path] | None = None,
    seven_zip_ac: Callable[[Path, Path], Path] | None = None,
    appx_kur: Callable[[Path, list[Path]], None] | None = None,
) -> HazirUygulama:
    """Listeden uygulamayı hazırlar (indirme/doğrulama/açma ya da Appx konumu)."""
    kayit = _liste_oku(liste_yolu).get(uygulama)
    if kayit is None:
        raise SystemExit(f"listede yok: {uygulama}")

    aumid = str(kayit.get("aumid") or "").strip()
    al = indirici or dosya_indir
    if aumid:
        if kayit.get("adres"):
            ekler = kayit.get("bagimliliklar") or []
            bagimliliklar = [_dogrulanmis_indir(ek, dizin, uygulama, al) for ek in ekler]
            (appx_kur or msix_kur)(_dogrulanmis_indir(kayit, dizin, uygulama, al), bagimliliklar)
        bul = appx_bul or aumid_klasor_bul
        return HazirUygulama(klasor=bul(aumid), exe="", aumid=aumid)

    bicim = str(kayit["bicim"])
    exe_adi = str(kayit["exe"])
    hedef_dosya = _dogrulanmis_indir(kayit, dizin, uygulama, al)

    acilan = dizin / f"{uygulama}-acilan"
    if acilan.exists():
        shutil.rmtree(acilan)

    if bicim == "zip":
        kok = zip_ac(hedef_dosya, acilan)
    elif bicim == "7z_nsis":
        kok = (seven_zip_ac or nsis_ac)(hedef_dosya, acilan)
    else:
        raise SystemExit(f"bilinmeyen biçim: {bicim} ({uygulama})")

    klasor, bulunan_exe = exe_bul(kok, exe_adi)
    return HazirUygulama(klasor=klasor, exe=bulunan_exe, aumid="")


def main(argv: list[str] | None = None) -> int:
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(encoding="utf-8")
    if isinstance(sys.stderr, io.TextIOWrapper):
        sys.stderr.reconfigure(encoding="utf-8")
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 2:
        raise SystemExit(__doc__)
    sonuc = indir(args[0], Path(args[1]))
    satirlar = [
        f"klasor={sonuc.klasor}",
        f"exe={sonuc.exe}",
        f"aumid={sonuc.aumid}",
    ]
    cikti_metni = "\n".join(satirlar)
    print(cikti_metni)
    github_cikti = os.environ.get("GITHUB_OUTPUT")
    if github_cikti:
        with open(github_cikti, "a", encoding="utf-8", newline="\n") as f:
            f.write(cikti_metni + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
