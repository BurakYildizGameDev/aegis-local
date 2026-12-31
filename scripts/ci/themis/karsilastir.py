"""Themis ölçümünün sonucu: hangi araç hangi bilinen çökmeye ulaştı (ADR 0098)?

Kullanım: python scripts/ci/themis/karsilastir.py <indirilen_dizin> [--md cikti.md]

Dizinde `<uygulama>-<araç>-<tohum>` ve `<uygulama>-betik-<hata>` koşuları aranır. Çökme iki araçta da
telefonun günlüğünden okunur, araçların kendi raporundan değil. AegisLocal için ayrıca hatanın rapora girip
girmediği yazılır.
"""

from __future__ import annotations

import argparse
import gzip
import json
import re
import sys
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from statistics import median
from typing import Any

import yaml

LISTE = Path(__file__).parents[1] / "gercek/themis.yaml"
ARACLAR = ("aegis", "monkey")
PENCERE_S = 5.0  # imzanın iki parçası aynı süreçte en çok bu kadar arayla yazılmış olmalı
_SATIR = re.compile(r"^\s*(\d+\.\d+)\s+(?:\S+\s+)??(\d+)\s+(\d+)\s+([VDIWEF])\s+(.*?)\s*: ?(.*)$")
_ISTISNA = re.compile(r"^(?:Caused by: )?((?:[\w$]+\.)+[\w$]*(?:Exception|Error|Throwable)[\w$]*)")
_CERCEVE = re.compile(r"^at ([\w.$<>/-]+)\(")
_SISTEM = (
    "android.",
    "androidx.",
    "java.",
    "javax.",
    "kotlin.",
    "kotlinx.",
    "dalvik.",
    "libcore.",
    "com.android.",
)


@dataclass(frozen=True)
class Satir:
    zaman: float
    surec: int
    is_parcacigi: int
    etiket: str
    metin: str


@dataclass
class Kosu:
    uygulama: str
    arac: str
    ek: str  # tohum ya da betikte hata numarası
    gunluk: bool = False
    bulunan: dict[str, float] = field(default_factory=dict)  # hata → koşunun kaçıncı saniyesinde
    raporlanan: set[str] = field(default_factory=set)
    cokmeler: set[tuple[str, str]] = field(default_factory=set)


def satirlar(metin: str) -> Iterator[Satir]:
    """`logcat -v epoch` çıktısı; tanınmayan satırlar atlanır."""
    for ham in metin.splitlines():
        if m := _SATIR.match(ham):
            yield Satir(float(m[1]), int(m[2]), int(m[3]), m[5], m[6])


def ilk_gorulme(kayit: list[Satir], imza: list[str]) -> float | None:
    """İmzanın bütün parçalarının aynı süreçte, sırayla ve `PENCERE_S` içinde yazıldığı ilk an."""
    for i, satir in enumerate(kayit):
        if imza[0] not in satir.metin:
            continue
        kalan = imza[1:]
        for sonraki in kayit[i:]:
            if not kalan or sonraki.zaman - satir.zaman > PENCERE_S:
                break
            if sonraki.surec == satir.surec and kalan[0] in sonraki.metin:
                kalan = kalan[1:]
        if not kalan:
            return satir.zaman
    return None


def benzersiz_cokmeler(kayit: list[Satir], paket: str) -> set[tuple[str, str]]:
    """Uygulamanın çökmeleri: (en içteki istisna, onun sistem dışı ilk çerçevesi). Satır numarası sayılmaz."""
    sonuc = set()
    for i, satir in enumerate(kayit):
        acra = satir.metin.startswith("ACRA caught a") and satir.metin.rstrip().endswith(f"for {paket}")
        if not (acra or satir.metin.startswith("FATAL EXCEPTION")):
            continue
        istisna = cerceve = ""
        bizim = acra
        for sonraki in kayit[i + 1 :]:
            if sonraki.zaman - satir.zaman > PENCERE_S:
                break
            if (sonraki.surec, sonraki.is_parcacigi, sonraki.etiket) != (
                satir.surec,
                satir.is_parcacigi,
                satir.etiket,
            ):
                continue
            metin = sonraki.metin.strip()
            if metin.startswith(("FATAL EXCEPTION", "ACRA caught a")):
                break
            if metin.startswith("Process: "):
                bizim = bizim or metin[9:].split(",")[0].split(":")[0] == paket
            elif m := _ISTISNA.match(metin):
                istisna, cerceve = m[1], ""
            elif (m := _CERCEVE.match(metin)) and not cerceve and not m[1].startswith(_SISTEM):
                cerceve = m[1]
        if bizim and istisna:
            sonuc.add((istisna, cerceve))
    return sonuc


def raporda(rapor: Path, imza: list[str]) -> bool:
    """Çökme bulgularından birinin açıklaması ve yığın kanıtı imzanın bütün parçalarını taşıyor mu?"""
    for bulgu in json.loads(rapor.read_text(encoding="utf-8")).get("findings") or []:
        if not str(bulgu["rule_id"]).startswith(("STAB-", "CMP-")):
            continue
        metin = "\n".join([bulgu.get("title") or "", bulgu.get("description") or ""])
        for kanit in bulgu.get("evidence") or []:
            yol = rapor.parent / str(kanit.get("path"))
            if kanit.get("kind") == "stacktrace" and yol.is_file():
                metin += "\n" + yol.read_text(encoding="utf-8", errors="replace")
        if all(parca in metin for parca in imza):
            return True
    return False


def kosu_oku(dizin: Path, uygulama: str, arac: str, ek: str, kayit: dict[str, Any]) -> Kosu:
    kosu = Kosu(uygulama, arac, ek)
    gunluk = dizin / "logcat.txt.gz"
    basladi = dizin / "basladi"
    if not gunluk.is_file() or not basladi.is_file():
        return kosu
    kosu.gunluk = True
    ilk = float(basladi.read_text().strip())
    with gzip.open(gunluk, "rt", encoding="utf-8", errors="replace") as f:
        satir = [s for s in satirlar(f.read()) if s.zaman >= ilk]
    satir.sort(key=lambda s: s.zaman)
    kosu.cokmeler = benzersiz_cokmeler(satir, str(kayit["paket"]))
    rapor = next(iter(sorted(dizin.glob("*/report.json"))), None)
    for hata, bilgi in kayit["hatalar"].items():
        an = ilk_gorulme(satir, bilgi["imza"])
        if an is not None:
            kosu.bulunan[hata] = an - ilk
        if rapor is not None and raporda(rapor, bilgi["imza"]):
            kosu.raporlanan.add(hata)
    return kosu


def oku(kok: Path, liste: dict[str, Any]) -> list[Kosu]:
    kosular: dict[tuple[str, str, str], Kosu] = {}
    for dizin in sorted(p for p in kok.rglob("*") if p.is_dir()):
        m = re.fullmatch(r"(.+)-(aegis|monkey|betik)-(\d+)", dizin.name)
        if m is None or m[1] not in liste:  # indirilen dizinin kendisi (themis-…) de böyle elenir
            continue
        anahtar = (m[1], m[2], m[3])
        if anahtar not in kosular:
            kosular[anahtar] = kosu_oku(dizin, *anahtar, liste[m[1]])
    return list(kosular.values())


def _hucre(kosular: list[Kosu], hata: str) -> str:
    olculen = [k for k in kosular if k.gunluk]
    sureler = [k.bulunan[hata] for k in olculen if hata in k.bulunan]
    ek = f" ({median(sureler) / 60:.0f} dk)" if sureler else ""
    return f"{len(sureler)}/{len(olculen)}{ek}"


def tablo(kosular: list[Kosu], liste: dict[str, Any]) -> str:
    cikti = [
        "| Hata | Uygulama | Android 11'de üretildi | AegisLocal | Rapora girdi | Monkey |",
        "|---|---|---|---|---|---|",
    ]
    en_az_bir: dict[str, set[str]] = {arac: set() for arac in ARACLAR}
    for uygulama, kayit in liste.items():
        for hata in kayit["hatalar"]:
            grup = {a: [k for k in kosular if (k.uygulama, k.arac) == (uygulama, a)] for a in ARACLAR}
            betik = next(
                (k for k in kosular if (k.uygulama, k.arac, k.ek) == (uygulama, "betik", hata)), None
            )
            uretildi = (
                "-" if betik is None or not betik.gunluk else ("evet" if hata in betik.bulunan else "hayır")
            )
            for arac in ARACLAR:
                if any(hata in k.bulunan for k in grup[arac]):
                    en_az_bir[arac].add(hata)
            aegis = [k for k in grup["aegis"] if k.gunluk]
            raporda_n = sum(hata in k.raporlanan for k in aegis)
            cikti.append(
                f"| #{hata} | {uygulama} | {uretildi} | {_hucre(aegis, hata)} | {raporda_n}/{len(aegis)} "
                f"| {_hucre(grup['monkey'], hata)} |"
            )
    toplam = sum(len(k["hatalar"]) for k in liste.values())
    cikti += [
        "",
        "| Araç | En az bir tohumda bulunan | Bütün benzersiz çökmeler | Ölçülen koşu |",
        "|---|---|---|---|",
    ]
    for arac in ARACLAR:
        olculen = [k for k in kosular if k.arac == arac and k.gunluk]
        cokmeler = {(k.uygulama, *c) for k in olculen for c in k.cokmeler}
        cikti.append(f"| {arac} | {len(en_az_bir[arac])}/{toplam} | {len(cokmeler)} | {len(olculen)} |")
    return "\n".join(cikti) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("dizin", type=Path)
    parser.add_argument("--md", type=Path)
    args = parser.parse_args(argv)
    liste = yaml.safe_load(LISTE.read_text(encoding="utf-8"))["uygulamalar"]
    kosular = oku(args.dizin, liste)
    metin = tablo(kosular, liste)
    print(metin)
    if args.md:
        args.md.write_text(metin, encoding="utf-8")
    return 0 if any(k.gunluk for k in kosular) else 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    sys.exit(main())
