"""CI koşucusunda açık kalan Arama/Başlat panelini Esc ile kapatır (yalnız tek kullanımlık koşucu).

windows-11-arm imajında kurulum ekranı (WWAHost) kapatılınca altından Arama paneli çıkıyor. Panel açıkken
Windows başka pencereyi öne almıyor; koşu tek ekran okuyamadan bitiyordu (ilk üç kabul matrisi: ARM %33).
Ölçüldü (W10, 5 yöntem): beklemek ve kabuğu yeniden başlatmak işe yaramıyor, tek Esc yetiyor.
Sürücünün kendisi yabancı pencereye girdi göndermez; bu yüzden adım ürünün değil CI hazırlığının parçasıdır.
"""

from __future__ import annotations

import io
import os
import sys
import time

from aegis.drivers.windows import keys, win32

PANELLER = frozenset({"searchhost.exe", "startmenuexperiencehost.exe"})
DENEME = 5


def on_plan() -> str:
    hwnd = win32.foreground_window()
    info = win32.window_info(hwnd) if hwnd else None
    return info.process_name if info is not None else ""


def main() -> int:
    if os.environ.get("GITHUB_ACTIONS") != "true":
        print("Yalnız GitHub Actions koşucusunda çalışır: açık pencereye tuş gönderir.", file=sys.stderr)
        return 2
    for _ in range(DENEME):
        surec = on_plan()
        if surec.lower() not in PANELLER:
            print(f"ön plan: {surec or '-'}")
            return 0
        print(f"açık panel Esc ile kapatılıyor: {surec}")
        win32.send_key_events(keys.combo_events("escape"))
        time.sleep(2)
    print(f"::error::Ön planı tutan panel kapanmadı: {on_plan()}")
    return 1


if __name__ == "__main__":
    for akis in (sys.stdout, sys.stderr):  # koşucunun cp1252 konsolu Türkçe harfte düşüyordu
        if isinstance(akis, io.TextIOWrapper):
            akis.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main())
