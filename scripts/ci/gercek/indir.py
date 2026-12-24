"""A-Faz 17: listedeki uygulamanın APK'sını F-Droid'den indirir ve SHA-256'sını denetler.

Kullanım: python scripts/ci/gercek/indir.py <uygulama> <dizin>
Çıktı: APK'nın yolu (stdout). GITHUB_OUTPUT varsa `apk` ve `paket` oraya da yazılır.
"""

from __future__ import annotations

import hashlib
import os
import sys
import time
import urllib.request
from pathlib import Path

import yaml

# GERCEK_LISTE: listenin adı (uygulamalar = 10 uygulama, genis = 50 uygulama).
LISTE = Path(__file__).with_name(os.environ.get("GERCEK_LISTE", "uygulamalar") + ".yaml")
ADRES = "https://f-droid.org/repo/{dosya}"
SURE_S = 300  # bir denemenin toplam süresi


def _yaz(adres: str, hedef: Path) -> None:
    """`timeout` yalnızca tek okumayı sınırlar: damla damla gelen indirme işin 45 dakikasını bitirdi."""
    son = time.monotonic() + SURE_S
    with urllib.request.urlopen(adres, timeout=60) as yanit, hedef.open("wb") as f:  # sabit https adresi
        while parca := yanit.read1(1024 * 1024):
            f.write(parca)
            if time.monotonic() > son:
                raise TimeoutError(f"{SURE_S} sn içinde inmedi")


def indir(uygulama: str, dizin: Path) -> tuple[Path, str]:
    kayit = yaml.safe_load(LISTE.read_text(encoding="utf-8"))["uygulamalar"].get(uygulama)
    if kayit is None:
        raise SystemExit(f"listede yok: {uygulama}")
    dosya = kayit.get("dosya") or f"{kayit['paket']}_{kayit['surum_kodu']}.apk"
    adres = kayit.get("adres") or ADRES.format(dosya=dosya)  # `adres`: F-Droid dışından (GitHub sürümü)
    hedef = dizin / dosya
    dizin.mkdir(parents=True, exist_ok=True)
    for deneme in range(1, 4):
        try:
            _yaz(adres, hedef)
            break
        except OSError as hata:
            if deneme == 3:
                raise SystemExit(f"indirilemedi: {adres}: {hata}") from hata
            time.sleep(10 * deneme)
    ozet = hashlib.sha256(hedef.read_bytes()).hexdigest()
    if ozet != kayit["sha256"]:
        hedef.unlink()
        raise SystemExit(f"SHA-256 tutmuyor: {uygulama}: beklenen {kayit['sha256']}, gelen {ozet}")
    return hedef, str(kayit["paket"])


def main() -> None:
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    apk, paket = indir(sys.argv[1], Path(sys.argv[2]))
    print(apk)
    cikti = os.environ.get("GITHUB_OUTPUT")
    if cikti:
        with open(cikti, "a", encoding="utf-8") as f:
            f.write(f"apk={apk}\npaket={paket}\n")


if __name__ == "__main__":
    main()
