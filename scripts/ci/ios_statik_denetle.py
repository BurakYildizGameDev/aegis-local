"""iOS statik hedeflerinin raporlarını beklenen kurallarla karşılaştırır (`ios-statik.yml`)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

# STATIC-IOS-006 yok: bağlayıcı iOS'ta PIE'yi kapatmaya izin vermez.
BEKLENEN = {
    "hatali": {f"STATIC-IOS-0{n:02}" for n in (1, 2, 4, 5, 7, 8, 9, 10, 11, 12, 13, 15, 16, 17)}
    | {"STATIC-SECRET-AWS"},
    "duzgun": set(),
    "simulator": set(),
}


def main(root: Path) -> int:
    hata = 0
    for ad, beklenen in BEKLENEN.items():
        report = json.loads(next((root / ad).glob("*/report.json")).read_text(encoding="utf-8"))
        bulunan = {f["rule_id"] for f in report["findings"]}
        eksik, fazla = sorted(beklenen - bulunan), sorted(bulunan - beklenen)
        print(f"{ad}: {len(bulunan)} kural; eksik {eksik}, fazla {fazla}")
        hata += bulunan != beklenen
    return int(hata > 0)


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1])))
