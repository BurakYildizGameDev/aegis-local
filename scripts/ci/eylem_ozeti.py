"""GitHub Actions için kısa Türkçe tarama özeti üretir."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

SEVIYELER = (
    ("critical", "Kritik"),
    ("high", "Yüksek"),
    ("medium", "Orta"),
    ("low", "Düşük"),
    ("info", "Bilgi"),
)
UZUNLUK = 140
# Başlık uygulamadan gelen metin taşıyabilir: tablo, bağlantı, resim ve HTML kuramasın, kimseye bildirim gitmesin.
KACIS = {
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    "|": "&#124;",
    "[": "&#91;",
    "]": "&#93;",
    "\\": "&#92;",
    "@": "@\u200b",
}


def temizle(deger: Any) -> str:
    """Markdown ve HTML içinde güvenli, kısa metin döndürür."""
    metin = " ".join(str(deger).replace("`", "").split())
    if len(metin) > UZUNLUK:
        metin = metin[: UZUNLUK - 1] + "…"  # kaçıştan önce: varlığın ortasından kesilmesin
    return "".join(KACIS.get(harf, harf) for harf in metin)


def ozet(rapor: dict[str, Any] | None, kod: int) -> str:
    """Rapor verisinden GitHub Markdown özeti oluşturur."""
    sonuclar = {
        0: "Eşik üstü bulgu yok.",
        1: "Eşik üstü bulgu var.",
        2: "Araç hatası: koşu tamamlanamadı.",
        3: "Yapılandırma hatası.",
        4: "Koşu başlayamadı.",
    }
    satirlar = ["## AegisLocal", "", sonuclar.get(kod, f"Beklenmeyen çıkış kodu: {kod}.")]
    if rapor is None:
        satirlar.extend(("", "Rapor üretilemedi."))
    else:
        bulgular_degeri = rapor.get("findings", [])
        bulgular = bulgular_degeri if isinstance(bulgular_degeri, list) else []
        sayilar = {sev: 0 for sev, _ in SEVIYELER}
        onem = {sev: sira for sira, (sev, _) in enumerate(SEVIYELER)}
        for bulgu in bulgular:
            if isinstance(bulgu, dict):
                sev = bulgu.get("severity", "")
                if isinstance(sev, str) and sev.lower() in sayilar:
                    sayilar[sev.lower()] += 1
        satirlar.extend(("", "| Önem | Sayı |", "|---|---:|"))
        satirlar.extend(f"| {ad} | {sayilar[sev]} |" for sev, ad in SEVIYELER)
        satirlar.extend(("", "| Önem | Kural | Başlık |", "|---|---|---|"))
        sirali_bulgular = sorted(
            bulgular,
            key=lambda bulgu: onem.get(
                str(bulgu.get("severity", "")).lower() if isinstance(bulgu, dict) else "",
                len(SEVIYELER),
            ),
        )
        for bulgu in sirali_bulgular[:10]:
            if not isinstance(bulgu, dict):
                continue
            sev_degeri = bulgu.get("severity", "")
            sev_text = str(sev_degeri).lower()
            ad = next((ad for sev, ad in SEVIYELER if sev == sev_text), temizle(sev_degeri))
            satirlar.append(
                f"| {temizle(ad)} | {temizle(bulgu.get('rule_id', ''))} | {temizle(bulgu.get('title', ''))} |"
            )
        if len(bulgular) > 10:
            satirlar.extend(("", f"{len(bulgular) - 10} bulgu daha var; tamamı report.html dosyasında."))
        summary_value = rapor.get("summary", {})
        summary = summary_value if isinstance(summary_value, dict) else {}
        satirlar.extend(
            (
                "",
                f"Görülen ekran: {temizle(summary.get('screens_discovered', 0))} · "
                f"Aksiyon: {temizle(summary.get('actions', 0))}",
            )
        )
    satirlar.extend(("", "Bu sonuç yalnız denenen alanları kapsar."))
    return "\n".join(satirlar) + "\n"


def main(argv: list[str]) -> int:
    """Komut satırından özeti yazdırır: <rapor klasörü> <çıkış kodu>."""
    if len(argv) != 2:
        print("kullanım: eylem_ozeti.py <rapor klasörü> <çıkış kodu>", file=sys.stderr)
        return 2
    report_dir = Path(argv[0])
    try:
        code = int(argv[1])
    except ValueError:
        code = -1
    rapor: dict[str, Any] | None = None
    try:
        with (report_dir / "report.json").open(encoding="utf-8") as dosya:
            parsed = json.load(dosya)
        if isinstance(parsed, dict):
            rapor = parsed
    except (OSError, ValueError):
        pass
    sys.stdout.write(ozet(rapor, code))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
