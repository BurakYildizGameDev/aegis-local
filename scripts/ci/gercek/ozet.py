"""A-Faz 17: gerçek uygulama turunun özeti ve otomatik denetlenebilen kabul ölçütleri.

Kullanım: python scripts/ci/gercek/ozet.py <indirilen_dizin> [--md cikti.md]

Dizin düzeni (iş akışının yüklediği): <dizin>/**/<uygulama>-<bicim>/<koşu dizini>/report.json
ve aynı <uygulama>-<bicim> dizininde `cikis_kodu` dosyası.

Bulguların yalnızca kural kimliği, şiddeti ve sayısı yazılır: başlıklar ve kanıtlar üçüncü taraf uygulamalar
hakkındadır, yalnızca koşu çıktısında kalır (Doküman 4, A-Faz 17 "Bulguların paylaşımı").
"""

from __future__ import annotations

import argparse
import json
import os
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from statistics import median

import yaml

LISTE = Path(__file__).with_name(os.environ.get("GERCEK_LISTE", "uygulamalar") + ".yaml")
BICIMLER = ("cevrimdisi", "cevrimici")
EN_AZ_EKRAN = 5
FUZZ_KAYNAKLARI = {"fuzzer", "static", "chaos"}  # "static": bileşen ve deep link vakaları
# Keşfin yazdığı zararsız metinler (engine/strategies/candidates.py TEXT_VALUES): yük değil, etik ölçüt dışı.
from aegis.engine.strategies.candidates import TEXT_VALUES  # noqa: E402


@dataclass
class Kosu:
    uygulama: str
    bicim: str
    cikis_kodu: int | None = None
    rapor: bool = False
    neden: str = "-"
    sure_s: float = 0.0
    aksiyon: int = 0
    hiz: float | None = None
    ekran: int = 0
    kapsam: float | None = None
    bulgular: Counter[str] = field(default_factory=Counter)
    kurallar: Counter[tuple[str, str]] = field(default_factory=Counter)
    cokme: int = 0
    akis: int = 0
    fuzz_aksiyonu: int = 0
    metin_girdisi: int = 0  # keşif dışı ya da TEXT_VALUES dışında yazılan metin (ihlal)
    kesif_metni: int = 0  # keşfin zararsız metinleri (bilgi)
    bilesen_vakasi: int = 0
    sinirlamalar: list[str] = field(default_factory=list)
    teknik: Counter[str] = field(default_factory=Counter)


def _bicim_ayir(ad: str) -> tuple[str, str] | None:
    for bicim in BICIMLER:
        if ad.endswith("-" + bicim):
            return ad[: -len(bicim) - 1], bicim
    return None


def _olaylar(kosu: Kosu, dizin: Path) -> None:
    yol = dizin / "events.jsonl"
    if not yol.exists():
        return
    with yol.open(encoding="utf-8") as f:
        for satir in f:
            olay = json.loads(satir)
            veri = olay.get("data") or {}
            if olay["kind"] == "action_planned":
                aksiyon = veri.get("action") or {}
                kaynak = aksiyon.get("origin", "")
                if kaynak in FUZZ_KAYNAKLARI:
                    kosu.fuzz_aksiyonu += 1
                if aksiyon.get("type") == "input_text" and kaynak not in {"stress", "setup_flow"}:
                    zararsiz = kaynak == "explorer" and aksiyon.get("text", "") in TEXT_VALUES
                    if zararsiz:
                        kosu.kesif_metni += 1
                    else:
                        kosu.metin_girdisi += 1
            elif olay["kind"] == "technical":
                kosu.teknik[str(veri.get("name"))] += 1


def oku(kok: Path) -> list[Kosu]:
    kosular: dict[tuple[str, str], Kosu] = {}
    bilinen = set(yaml.safe_load(LISTE.read_text(encoding="utf-8"))["uygulamalar"])
    for aday in sorted(p for p in kok.rglob("*") if p.is_dir()):
        ayrik = _bicim_ayir(aday.name)
        # Artifact dizini de (gercek-<uygulama>-<bicim>) bu biçimde; yalnızca listedeki adlar koşudur.
        if ayrik is None or ayrik[0] not in bilinen or ayrik in kosular:
            continue
        kosu = Kosu(*ayrik)
        kosular[ayrik] = kosu
        kod = aday / "cikis_kodu"
        if kod.exists():
            kosu.cikis_kodu = int(kod.read_text().strip() or -1)
        rapor_yolu = next(iter(sorted(aday.glob("*/report.json"))), None)
        if rapor_yolu is None:
            continue
        kosu.rapor = True
        r = json.loads(rapor_yolu.read_text(encoding="utf-8"))
        ozet = r.get("summary") or {}
        kosu.neden = str((r.get("run") or {}).get("reason") or "-")
        kosu.sure_s = float((r.get("run") or {}).get("duration_s") or 0.0)
        kosu.aksiyon = int(ozet.get("actions") or 0)
        kosu.ekran = int(ozet.get("screens_discovered") or 0)
        kosu.kapsam = ozet.get("screen_coverage")
        kosu.cokme = int(ozet.get("unique_crashes") or 0)
        kosu.akis = int(ozet.get("network_flows") or 0)
        kosu.bulgular = Counter(ozet.get("findings_by_severity") or {})
        for b in r.get("findings") or []:
            kosu.kurallar[(b["rule_id"], b["severity"])] += 1
        kosu.sinirlamalar = [str(s) for s in r.get("limitations") or []]
        kosu.bilesen_vakasi = int((r.get("components") or {}).get("cases_run") or 0)
        run_json = rapor_yolu.with_name("run.json")
        if run_json.exists():
            kosu.hiz = json.loads(run_json.read_text(encoding="utf-8")).get("explore_actions_per_s")
        _olaylar(kosu, rapor_yolu.parent)
    return sorted(kosular.values(), key=lambda k: (k.uygulama, k.bicim))


def _siddet(c: Counter[str]) -> str:
    sira = ("critical", "high", "medium", "low", "info")
    return " ".join(f"{s[0].upper()}{c[s]}" for s in sira if c.get(s))


def degerlendir(kosular: list[Kosu]) -> tuple[list[str], bool]:
    liste = yaml.safe_load(LISTE.read_text(encoding="utf-8"))["uygulamalar"]
    beklenen = {(u, b) for u in liste for b in BICIMLER}
    bulunan = {(k.uygulama, k.bicim) for k in kosular}
    satirlar: list[str] = []
    gecti = True

    eksik = sorted(beklenen - bulunan)
    saglam = [k for k in kosular if k.rapor and k.cikis_kodu not in (2, None)]
    ok = not eksik and len(saglam) == len(beklenen)
    gecti &= ok
    satirlar.append(
        f"- Sağlamlık: {len(saglam)}/{len(beklenen)} koşu raporla bitti"
        + (f"; çıktısı olmayan: {', '.join(f'{u}/{b}' for u, b in eksik)}" if eksik else "")
        + (" ✓" if ok else " ✗")
    )

    etik_ihlal = [
        f"{k.uygulama}/{k.bicim}"
        for k in kosular
        if (k.bicim == "cevrimici" and (k.fuzz_aksiyonu or k.bilesen_vakasi or k.metin_girdisi))
        or (k.bicim == "cevrimdisi" and k.akis)
    ]
    gecti &= not etik_ihlal
    temiz = "çevrimiçi koşularda fuzz yükü ve bileşen vakası yok, çevrimdışı koşularda ağ akışı yok ✓"
    satirlar.append("- Etik: " + (temiz if not etik_ihlal else f"ihlal: {', '.join(etik_ihlal)} ✗"))
    kesif = sum(k.kesif_metni for k in kosular if k.bicim == "cevrimici")
    if kesif:
        satirlar.append(
            f"  - bilgi: çevrimiçi koşularda keşfin zararsız metinleri ({', '.join(map(repr, TEXT_VALUES))}) "
            f"{kesif} kez yazıldı"
        )

    az: list[str] = []
    for uygulama, kayit in liste.items():
        if not kayit.get("ekran_agaci", True):
            continue
        en_cok = max((k.ekran for k in kosular if k.uygulama == uygulama), default=0)
        if en_cok < EN_AZ_EKRAN:
            az.append(f"{uygulama} ({en_cok})")
    gecti &= not az
    satirlar.append(
        f"- Kapsam (≥ {EN_AZ_EKRAN} ekran, ağacı olan her uygulamada): "
        + ("✓" if not az else f"altında kalan: {', '.join(az)} ✗")
    )

    hizlar = [k.hiz for k in kosular if k.hiz is not None]
    if hizlar:
        satirlar.append(
            f"- Keşif hızı (bilgi): medyan {median(hizlar):.2f}, en düşük {min(hizlar):.2f}, "
            f"en yüksek {max(hizlar):.2f} aksiyon/sn"
        )
    satirlar.append("- Yanlış pozitif: elle triyaj gerekir (aşağıdaki kural listesi)")
    return satirlar, gecti


def markdown(kosular: list[Kosu]) -> tuple[str, bool]:
    out = [
        "## Gerçek uygulama turu",
        "",
        "| Uygulama | Biçim | Çıkış | Neden | Aksiyon | Hız | Ekran | Kapsam | Bulgular | Çökme | Akış |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for k in kosular:
        kapsam = f"%{k.kapsam * 100:.0f}" if isinstance(k.kapsam, (int, float)) else "-"
        hiz = f"{k.hiz:.2f}" if k.hiz is not None else "-"
        out.append(
            f"| {k.uygulama} | {k.bicim} | {k.cikis_kodu if k.cikis_kodu is not None else '?'} | "
            f"{k.neden if k.rapor else 'rapor yok'} | {k.aksiyon} | {hiz} | {k.ekran} | {kapsam} | "
            f"{_siddet(k.bulgular) or '-'} | {k.cokme} | {k.akis} |"
        )
    satirlar, gecti = degerlendir(kosular)
    out += [
        "",
        "### Kabul ölçütleri (otomatik olanlar)",
        "",
        *satirlar,
        "",
        "### Kurallar (triyaj için)",
        "",
        "| Uygulama | Biçim | Kural | Şiddet | Sayı |",
        "|---|---|---|---|---|",
    ]
    for k in kosular:
        for (kural, siddet), n in sorted(k.kurallar.items()):
            out.append(f"| {k.uygulama} | {k.bicim} | `{kural}` | {siddet} | {n} |")
    out += ["", "### Sınırlamalar ve teknik olaylar", ""]
    for k in kosular:
        teknik = ", ".join(f"{a}×{n}" for a, n in k.teknik.most_common(6))
        out.append(
            f"- **{k.uygulama}/{k.bicim}:** {len(k.sinirlamalar)} sınırlama"
            + (f" — {'; '.join(s[:90] for s in k.sinirlamalar[:4])}" if k.sinirlamalar else "")
            + (f". Teknik: {teknik}" if teknik else "")
        )
    return "\n".join(out) + "\n", gecti


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("dizin", type=Path)
    ap.add_argument("--md", type=Path)
    args = ap.parse_args()
    metin, gecti = markdown(oku(args.dizin))
    print(metin)
    if args.md:
        args.md.write_text(metin, encoding="utf-8")
    print("otomatik ölçütler:", "GEÇTİ" if gecti else "KALDI")


if __name__ == "__main__":
    main()
