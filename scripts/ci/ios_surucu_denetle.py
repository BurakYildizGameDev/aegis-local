"""AegisNotlar koşularının raporlarını denetler (`ios-surucu.yml`).

Kullanım: ios_surucu_denetle.py <hatalı koşunun kökü> <düzgün koşunun kökü>"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

HATALAR = {
    "I01 istisna": ("STAB-CRASH-001", "NotEkrani kaydet"),
    "I02 bellek hatası": ("STAB-CRASH-002", ""),
    "I03 donma": ("STAB-ANR-001", "AyarEkrani rapor"),
    "I04 parola günlükte": ("PRIV-LOG-001", ""),
    "I05 parola depoda": ("PRIV-STORE-001", ""),
}
EN_AZ = 4  # keşif rastgeledir: kısa koşuda bir hataya hiç uğramayabilir


def bulgular(kok: Path) -> list[dict[str, Any]]:
    yol = next(kok.glob("*/report.json"))
    found = list(json.loads(yol.read_text(encoding="utf-8"))["findings"])
    for f in found:  # yığın bulgunun içinde değil, kanıt dosyasındadır
        f["yigin"] = [
            (yol.parent / e["path"]).read_text(encoding="utf-8")
            for e in f["evidence"]
            if e["kind"] == "stacktrace"
        ]
    return found


def main(hatali: Path, duzgun: Path) -> int:
    found = bulgular(hatali)
    metin = {json.dumps(f, ensure_ascii=False): f["rule_id"] for f in found}
    yakalanan = [
        ad
        for ad, (kural, iz) in HATALAR.items()
        if any(rule == kural and iz in text for text, rule in metin.items())
    ]
    print(f"hatalı: {len(yakalanan)}/{len(HATALAR)} yakalandı: {', '.join(yakalanan)}")
    temiz = [
        f"{f['rule_id']} {f['title']}" for f in bulgular(duzgun) if f["rule_id"].startswith(("STAB", "PRIV"))
    ]
    print(f"düzgün: {len(temiz)} yanlış alarm {temiz}")
    # Hatalı uygulamanın tek donması I03'tür; başka yığınlı donma yanlış alarmdır.
    donma = [
        f["title"] for f in found if f["rule_id"] == "STAB-ANR-001" and "rapor" not in "".join(f["yigin"])
    ]
    print(f"hatalı: {len(donma)} yanlış donma {donma}")
    return int(len(yakalanan) < EN_AZ or bool(temiz) or bool(donma))


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1]), Path(sys.argv[2])))
