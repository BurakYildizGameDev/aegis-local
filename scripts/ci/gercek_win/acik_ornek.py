"""W-Faz 9: koşucuda hedef uygulamanın açık örneklerini aracın kendi denetimiyle bulup kapatır (ADR 0047 §2).

Kullanım: python scripts/ci/gercek_win/acik_ornek.py <klasor> <app_id> [aumid|portable]

Araç, açık bir örnek varken kurulumu reddeder (`AppProcess.preexisting`: aynı exe ya da aynı paket ailesi).
Paketli uygulamanın ısındırmasından sonra kalan süreçler (ör. UWP ön başlatması) burada aynı ölçütle
kapatılır. Yalnız tek kullanımlık CI koşucusu içindir.
"""

from __future__ import annotations

import sys
import tempfile
import time
from pathlib import Path

import psutil

from aegis.drivers.windows.process import AppProcess, resolve_launch


def main(argv: list[str]) -> int:
    klasor, app_id = Path(argv[0]), argv[1]
    kip = argv[2] if len(argv) > 2 else "aumid"
    plan = resolve_launch(klasor, app_id, kip)
    with tempfile.TemporaryDirectory() as tmp:
        surec = AppProcess(plan, Path(tmp))
        for _ in range(30):
            acik = surec.preexisting()
            if not acik:
                print("açık örnek yok")
                return 0
            for pid in acik:
                try:
                    p = psutil.Process(pid)
                    print(f"kapatılıyor: {pid} {p.name()} {p.exe()}")
                    p.kill()
                except (psutil.NoSuchProcess, psutil.AccessDenied) as hata:
                    print(f"kapatılamadı: {pid} ({type(hata).__name__})")
            time.sleep(2)
        print(f"açık örnek kaldı: {surec.preexisting()}")
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
