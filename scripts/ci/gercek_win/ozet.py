"""W-Faz 9: Windows gerçek uygulama turu özeti ve otomatik kabul ölçütleri (ADR 0047 §2, §4, §8).

Kullanım: python scripts/ci/gercek_win/ozet.py <indirilen_dizin> [--md cikti.md] [--uygulama ad]

Dizin düzeni (iş akışının yüklediği): <dizin>/**/<uygulama>/<koşu dizini>/report.json
ve aynı <uygulama> dizininde `cikis_kodu` dosyası.

Bulguların yalnızca kural kimliği, şiddeti ve sayısı yazılır: başlıklar, açıklamalar ve kanıtlar
üçüncü taraf uygulamalar hakkındadır ve yalnızca koşu çıktısında kalır.
"""

from __future__ import annotations

import argparse
import fnmatch
import io
import json
import sys
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from statistics import median
from typing import Any

import yaml

LISTE = Path(__file__).with_name("uygulamalar.yaml")
# Yol haritası §1.5'te "İyi" yazan türler; ölçüt yalnız bunları bağlar. "Kısmen" türlerin (WinForms gibi)
# oranı bilgi satırında yazılır, turu kırmızı yapmaz. Tür "İyi"ye çıkarılırsa buraya da eklenir.
IYI_TURLER = frozenset({"wpf", "winui", "win32"})
MIN_KAPSAM = 0.60
CHROMIUM_NOTU = "erişilebilirlik bayrağıyla yeniden başlatıldı"
# İş akışı, araç 17 dk içinde bitmeyince çıkış kodu yerine bunu yazar ve yığın dökümünü alır.
ZAMAN_ASIMI = "zaman_asimi"
ASILI_NOTU = "17 dk içinde bitmedi; yığın dökümü asili_yigin.txt"


# (W9, ADR 0047 §2) Hedef olamayacak süreçler; src/aegis/drivers/windows/process.py FOREIGN_IMAGES ile aynı.
YABANCI_SURECLER = frozenset(
    {
        "msedge.exe",
        "chrome.exe",
        "firefox.exe",
        "iexplore.exe",
        "brave.exe",
        "opera.exe",
        "vivaldi.exe",
        "outlook.exe",
        "olk.exe",
        "thunderbird.exe",
        "explorer.exe",
    }
)


@dataclass
class Kosu:
    uygulama: str
    tur: str
    cikis_kodu: int | None = None
    rapor: bool = False
    motor_hatasi: bool = False
    neden: str = "-"
    sure_s: float = 0.0
    aksiyon: int = 0
    aksiyon_dk: float | None = None
    pencereler: list[str] = field(default_factory=list)
    referans_pencereler: list[str] = field(default_factory=list)
    ulasilan_referans: int = 0
    kapsam: float | None = None
    hedef_ekran: int | None = None
    kor_ekran: int | None = None
    medyan_etkilesimli: float | None = None
    adli_oran: float | None = None
    chromium_erisilebilirlik: bool = False
    asili: bool = False
    # (W9) Hedef sayılan tarayıcı/kabuk ekranları: aracın başka bir uygulamaya dokunduğunu gösterir
    yabanci_hedef: Counter[str] = field(default_factory=Counter)
    # (W9b) exe ve `surecler`; boşsa (listede ikisi de yok) yalnız YABANCI_SURECLER denetlenir
    beklenen_surecler: frozenset[str] = frozenset()
    bulgular: Counter[str] = field(default_factory=Counter)
    kurallar: Counter[tuple[str, str]] = field(default_factory=Counter)
    sinirlamalar: list[str] = field(default_factory=list)
    teknik: Counter[str] = field(default_factory=Counter)


def _liste_oku(liste_yolu: Path) -> dict[str, dict[str, Any]]:
    veri = yaml.safe_load(liste_yolu.read_text(encoding="utf-8"))
    if not isinstance(veri, dict) or not isinstance(veri.get("uygulamalar"), dict):
        raise SystemExit(f"geçersiz liste dosyası: {liste_yolu}")
    return {str(k): v for k, v in veri["uygulamalar"].items()}


def _beklenen_liste(liste_yolu: Path, uygulama: str | None = None) -> dict[str, dict[str, Any]]:
    tum = _liste_oku(liste_yolu)
    if uygulama:
        if uygulama not in tum:
            raise SystemExit(f"listede yok: {uygulama}")
        return {uygulama: tum[uygulama]}
    return tum


def _olaylari_oku(kosu: Kosu, olay_yolu: Path) -> bool:
    """`events.jsonl` dosyasını okur; hedef ekran gözlemi varsa True döner."""
    if not olay_yolu.is_file():
        return False
    hedef_son: dict[str, dict[str, Any]] = {}
    pencereler: set[str] = set()
    with olay_yolu.open(encoding="utf-8") as f:
        for indeks, ham in enumerate(f):
            satir = ham.strip()
            if not satir:
                continue
            try:
                olay = json.loads(satir)
            except json.JSONDecodeError:
                continue
            if not isinstance(olay, dict):
                continue
            tur = olay.get("kind")
            veri = olay.get("data") or {}
            if not isinstance(veri, dict):
                continue
            if tur == "screen_observed" and veri.get("is_target_app"):
                surec = str(veri.get("foreground_app") or "").casefold()
                if surec in YABANCI_SURECLER or (
                    surec and kosu.beklenen_surecler and surec not in kosu.beklenen_surecler
                ):
                    kosu.yabanci_hedef[surec] += 1
                anahtar = str(veri.get("screen_hash") or f"__gozlem_{indeks}")
                hedef_son[anahtar] = veri
                pencere = str(veri.get("window_name") or "").strip()
                if pencere:
                    pencereler.add(pencere)
            elif tur == "technical":
                ad = str(veri.get("name") or "")
                if ad:
                    kosu.teknik[ad] += 1
                if ad == "chromium_accessibility":
                    kosu.chromium_erisilebilirlik = True
                elif ad == "engine_error":
                    kosu.motor_hatasi = True

    if pencereler:
        kosu.pencereler = sorted(pencereler, key=str.casefold)
    if not hedef_son:
        return False

    kosu.hedef_ekran = len(hedef_son)
    kosu.kor_ekran = sum(1 for d in hedef_son.values() if not d.get("tree_available", True))
    aksiyonlular = [
        int(d["actionable_count"]) for d in hedef_son.values() if d.get("actionable_count") is not None
    ]
    kosu.medyan_etkilesimli = float(median(aksiyonlular)) if aksiyonlular else None
    ciftler = [
        (int(d["actionable_count"]), int(d["named_actionable_count"]))
        for d in hedef_son.values()
        if d.get("actionable_count") is not None and d.get("named_actionable_count") is not None
    ]
    toplam_etkilesimli = sum(a for a, _ in ciftler)
    toplam_adli = sum(n for _, n in ciftler)
    kosu.adli_oran = (toplam_adli / toplam_etkilesimli) if toplam_etkilesimli > 0 else None
    return True


def _rapor_bul(aday: Path) -> Path | None:
    dogrudan = aday / "report.json"
    if dogrudan.is_file():
        return dogrudan
    return next(iter(sorted(aday.rglob("report.json"))), None)


def _olay_bul(aday: Path, rapor_yolu: Path | None) -> Path | None:
    if rapor_yolu is not None:
        yan = rapor_yolu.with_name("events.jsonl")
        if yan.is_file():
            return yan
    return next(iter(sorted(aday.rglob("events.jsonl"))), None)


def oku(kok: Path, *, liste_yolu: Path = LISTE, uygulama: str | None = None) -> list[Kosu]:
    liste = _beklenen_liste(liste_yolu, uygulama)
    sira = {ad: i for i, ad in enumerate(liste)}
    kosular: dict[str, Kosu] = {}

    sayilan: list[Path] = []
    for aday in sorted(p for p in kok.rglob("*") if p.is_dir()):
        ad = aday.name
        if ad not in liste or any(k in aday.parents for k in sayilan):
            continue  # koşu çıktısının içindeki aynı adlı klasör (uygulama kopyası) ayrı koşu değildir
        sayilan.append(aday)
        kayit = liste[ad]
        referans = [str(p).strip() for p in (kayit.get("pencereler") or []) if str(p).strip()]
        # Aynı uygulamanın tekrarları (`gercek-tur:<uygulama>*<n>`) ayrı satırdır.
        onceki = sum(1 for k in kosular if _temel_ad(k) == ad)
        anahtar = f"{ad} #{onceki + 1}" if onceki else ad
        kosu = Kosu(uygulama=anahtar, tur=str(kayit.get("tur") or "-"), referans_pencereler=referans)
        beklenen = [kayit.get("exe"), *(kayit.get("surecler") or [])]
        kosu.beklenen_surecler = frozenset(str(s).casefold() for s in beklenen if s)
        kosular[anahtar] = kosu

        kod_dosyasi = aday / "cikis_kodu"
        if kod_dosyasi.is_file():
            ham_kod = kod_dosyasi.read_text(encoding="utf-8", errors="replace").strip()
            try:
                kosu.cikis_kodu = int(ham_kod)
            except ValueError:
                kosu.cikis_kodu = -1
                kosu.asili = ham_kod == ZAMAN_ASIMI

        rapor_yolu = _rapor_bul(aday)
        olay_yolu = _olay_bul(aday, rapor_yolu)
        olay_gozlemi = _olaylari_oku(kosu, olay_yolu) if olay_yolu is not None else False

        if rapor_yolu is not None:
            kosu.rapor = True
            r = json.loads(rapor_yolu.read_text(encoding="utf-8"))
            run_bolum = r.get("run") or {}
            ozet_bolum = r.get("summary") or {}
            kosu.neden = str(run_bolum.get("reason") or "-")
            if kosu.neden == "error":
                kosu.motor_hatasi = True
            kosu.sure_s = float(run_bolum.get("duration_s") or 0.0)
            kosu.aksiyon = int(ozet_bolum.get("actions") or 0)
            kosu.aksiyon_dk = (kosu.aksiyon / (kosu.sure_s / 60.0)) if kosu.sure_s > 0 else None

            for bulgu in r.get("findings") or []:
                if not isinstance(bulgu, dict):
                    continue
                kural = str(bulgu.get("rule_id") or "")
                siddet = str(bulgu.get("severity") or "")
                if kural:
                    kosu.kurallar[(kural, siddet)] += 1

            siddetler = ozet_bolum.get("findings_by_severity")
            kosu.bulgular = (
                Counter({str(k): int(v) for k, v in siddetler.items()})
                if isinstance(siddetler, dict) and siddetler
                else Counter(s for (_, s), n in kosu.kurallar.items() for _ in range(n))
            )

            kosu.sinirlamalar = [str(s) for s in (r.get("limitations") or [])]

            kapsam_bolum = r.get("coverage") or {}
            if not kosu.pencereler and isinstance(kapsam_bolum.get("visited_windows"), list):
                kosu.pencereler = sorted(
                    {str(w).strip() for w in kapsam_bolum["visited_windows"] if str(w).strip()},
                    key=str.casefold,
                )
            if not olay_gozlemi and isinstance(kapsam_bolum.get("ui_tree"), dict):
                agac = kapsam_bolum["ui_tree"]
                if agac.get("target_screens") is not None:
                    kosu.hedef_ekran = int(agac["target_screens"])
                if agac.get("blind_screens") is not None:
                    kosu.kor_ekran = int(agac["blind_screens"])
                if agac.get("median_actionable") is not None:
                    kosu.medyan_etkilesimli = float(agac["median_actionable"])
                if agac.get("named_ratio") is not None:
                    kosu.adli_oran = float(agac["named_ratio"])

        if referans:
            ref_kume = {p.casefold() for p in referans}
            gorulen = [w.casefold() for w in kosu.pencereler]
            ulasilan = {r for r in ref_kume if any(_pencere_eslesir(r, w) for w in gorulen)}
            kosu.ulasilan_referans = len(ulasilan)
            kosu.kapsam = len(ulasilan) / len(ref_kume)

    return sorted(kosular.values(), key=lambda k: (sira.get(_temel_ad(k.uygulama), 999), k.uygulama))


def _temel_ad(uygulama: str) -> str:
    """`appflowy #2` → `appflowy` (aynı uygulamanın tekrar koşusu)."""
    return uygulama.split(" #", 1)[0]


def _pencere_eslesir(referans: str, pencere: str) -> bool:
    """Referans girdisi birebir ad ya da `*`/`?` içeren kalıptır (ör. `* - Notepad++*`: başlıkta dosya adı
    değişir). İkisi de casefold edilmiş gelir."""
    if any(c in referans for c in "*?["):
        return fnmatch.fnmatchcase(pencere, referans)
    return pencere == referans


def _siddet(c: Counter[str]) -> str:
    sira = ("critical", "high", "medium", "low", "info")
    return " ".join(f"{s[0].upper()}{c[s]}" for s in sira if c.get(s))


def _md_hucre(metin: str) -> str:
    return " ".join(metin.splitlines()).replace("|", r"\|")


def _saglam_mi(k: Kosu) -> bool:
    return k.rapor and not k.motor_hatasi and k.cikis_kodu in (0, 1) and k.neden != "error"


def degerlendir(
    kosular: list[Kosu],
    *,
    liste_yolu: Path = LISTE,
    uygulama: str | None = None,
) -> tuple[list[str], bool]:
    liste = _beklenen_liste(liste_yolu, uygulama)
    harita = {k.uygulama: k for k in kosular}
    satirlar: list[str] = []
    gecti = True

    eksik = [ad for ad in liste if ad not in harita]
    bozuk = [ad for ad in liste if ad in harita and not _saglam_mi(harita[ad])]
    # Tekrar koşuları da raporla bitmeli; biri bitmezse uygulama sağlam sayılmaz.
    bozuk += [k.uygulama for k in kosular if k.uygulama != _temel_ad(k.uygulama) and not _saglam_mi(k)]
    saglam_sayisi = len(liste) - len(eksik) - len({_temel_ad(b) for b in bozuk})
    saglam_ok = bool(liste) and not eksik and not bozuk
    gecti &= saglam_ok
    ek: list[str] = []
    if eksik:
        ek.append(f"çıktısı olmayan: {', '.join(eksik)}")
    if bozuk:
        ek.append(f"rapor yok/motor hatası: {', '.join(bozuk)}")
    satirlar.append(
        f"- Sağlamlık: {saglam_sayisi}/{len(liste)} uygulama raporla ve motor hatasız bitti"
        + (f"; {'; '.join(ek)}" if ek else "")
        + (" ✓" if saglam_ok else " ✗")
    )

    kapsam_denetlenen: list[str] = []
    dusuk_kapsam: list[str] = []
    bilgi: list[str] = []
    for ad, kayit in liste.items():
        tur = str(kayit.get("tur") or "")
        referans = [str(p).strip() for p in (kayit.get("pencereler") or []) if str(p).strip()]
        if not referans:
            continue
        k = harita.get(ad)
        oran = k.kapsam if k is not None and k.kapsam is not None else 0.0
        if tur not in IYI_TURLER:
            isaret = "" if oran >= MIN_KAPSAM else ", %60 altında"
            bilgi.append(f"{ad} ({tur}, %{oran * 100:.0f}{isaret})")
            continue
        kapsam_denetlenen.append(ad)
        if oran < MIN_KAPSAM:
            dusuk_kapsam.append(f"{ad} ({tur}, %{oran * 100:.0f})")

    kapsam_ok = not dusuk_kapsam
    gecti &= kapsam_ok
    if not kapsam_denetlenen:
        satirlar.append("- Kapsam (İyi türlerde ≥ %60): referans pencere listesi henüz boş (atlandı) ✓")
    elif kapsam_ok:
        satirlar.append(
            f"- Kapsam (İyi türlerde ≥ %60): {len(kapsam_denetlenen)}/{len(kapsam_denetlenen)} geçti ✓"
        )
    else:
        satirlar.append(f"- Kapsam (İyi türlerde ≥ %60): altında kalan: {', '.join(dusuk_kapsam)} ✗")

    if bilgi:
        satirlar.append(f"- Kapsam (Kısmen türler, bilgi; ölçüt değil): {', '.join(bilgi)}")

    yabanci = [
        f"{k.uygulama} ({', '.join(f'{s}×{n}' for s, n in sorted(k.yabanci_hedef.items()))})"
        for k in kosular
        if k.yabanci_hedef
    ]
    gecti &= not yabanci
    satirlar.append(
        "- Başka uygulamaya dokunulmadı (beklenen süreç dışında hedef yok): "
        + (f"hedef sayılan: {'; '.join(yabanci)} ✗" if yabanci else "✓")
    )
    satirlar.append("- Yanlış pozitif: elle triyaj gerekir (aşağıdaki kural sayıları)")
    return satirlar, gecti


def markdown(
    kosular: list[Kosu],
    *,
    liste_yolu: Path = LISTE,
    uygulama: str | None = None,
) -> tuple[str, bool]:
    out = [
        "## Windows gerçek uygulama turu",
        "",
        "| Uygulama | Tür | Rapor | Çıkış | Neden | Süre | Aksiyon | Aksiyon/dk | "
        "Pencereler | Kapsam | Hedef ekran | Kör ekran | Medyan öğe | Adlı oran | Bulgular | Not |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for k in kosular:
        rapor_metni = "evet" if k.rapor else "hayır"
        cikis_metni = str(k.cikis_kodu) if k.cikis_kodu is not None else "?"
        sure_metni = f"{k.sure_s:.0f} sn" if k.rapor else "-"
        hiz_metni = f"{k.aksiyon_dk:.1f}" if k.aksiyon_dk is not None else "-"
        pencere_metni = f"{len(k.pencereler)} ({_md_hucre(', '.join(k.pencereler))})" if k.pencereler else "0"
        kapsam_metni = (
            f"%{k.kapsam * 100:.0f} ({k.ulasilan_referans}/{len(k.referans_pencereler)})"
            if k.kapsam is not None
            else "-"
        )
        hedef_metni = str(k.hedef_ekran) if k.hedef_ekran is not None else "-"
        kor_metni = str(k.kor_ekran) if k.kor_ekran is not None else "-"
        medyan_metni = f"{k.medyan_etkilesimli:g}" if k.medyan_etkilesimli is not None else "-"
        adli_metni = f"%{k.adli_oran * 100:.0f}" if k.adli_oran is not None else "-"
        notlar = [n for n, var in ((ASILI_NOTU, k.asili), (CHROMIUM_NOTU, k.chromium_erisilebilirlik)) if var]
        not_metni = "; ".join(notlar) or "-"

        out.append(
            f"| {k.uygulama} | {k.tur} | {rapor_metni} | {cikis_metni} | {_md_hucre(k.neden)} | "
            f"{sure_metni} | {k.aksiyon} | {hiz_metni} | {pencere_metni} | {kapsam_metni} | "
            f"{hedef_metni} | {kor_metni} | {medyan_metni} | {adli_metni} | "
            f"{_siddet(k.bulgular) or '-'} | {not_metni} |"
        )

    satirlar, gecti = degerlendir(kosular, liste_yolu=liste_yolu, uygulama=uygulama)
    out += [
        "",
        "### Kabul ölçütleri (otomatik olanlar)",
        "",
        *satirlar,
        "",
        "### Kurallar (triyaj için — yalnız kural kimliği, şiddet ve sayı)",
        "",
        "| Uygulama | Tür | Kural | Şiddet | Sayı |",
        "|---|---|---|---|---|",
    ]
    for k in kosular:
        for (kural, siddet), sayi in sorted(k.kurallar.items()):
            out.append(f"| {k.uygulama} | {k.tur} | `{_md_hucre(kural)}` | {siddet} | {sayi} |")

    out += ["", "### Sınırlamalar ve teknik olaylar", ""]
    for k in kosular:
        teknik = ", ".join(f"{ad}×{n}" for ad, n in k.teknik.most_common(6))
        ek_not = f"; {CHROMIUM_NOTU}" if k.chromium_erisilebilirlik else ""
        out.append(
            f"- **{k.uygulama} ({k.tur}):** {len(k.sinirlamalar)} sınırlama"
            + (f" — {'; '.join(_md_hucre(s[:90]) for s in k.sinirlamalar[:4])}" if k.sinirlamalar else "")
            + (f". Teknik: {teknik}" if teknik else "")
            + ek_not
        )
    return "\n".join(out) + "\n", gecti


def main(argv: Sequence[str] | None = None) -> int:
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(encoding="utf-8")
    if isinstance(sys.stderr, io.TextIOWrapper):
        sys.stderr.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="Windows gerçek uygulama turu özeti")
    ap.add_argument("dizin", type=Path)
    ap.add_argument("--md", type=Path, help="Markdown özetinin yazılacağı dosya")
    ap.add_argument("--liste", type=Path, default=LISTE, help="Uygulama listesi YAML dosyası")
    ap.add_argument("--uygulama", default=None, help="Yalnızca tek bir uygulamayı değerlendir")
    args = ap.parse_args(argv)

    kosular = oku(args.dizin, liste_yolu=args.liste, uygulama=args.uygulama)
    metin, gecti = markdown(kosular, liste_yolu=args.liste, uygulama=args.uygulama)
    print(metin)
    if args.md:
        args.md.write_text(metin, encoding="utf-8", newline="\n")
    print("otomatik ölçütler:", "GEÇTİ" if gecti else "KALDI")
    return 0 if gecti else 1


if __name__ == "__main__":
    raise SystemExit(main())
