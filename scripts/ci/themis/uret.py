"""Themis betiğinin takıldığı hataları kendi adımlarımızla üretir: uret.py <hata> <paket> <ağaç.xml>

Themis betikleri uygulamada hazır veri ya da başka bir dosya sırası varsayıyor. Bu adımlar yalnız hatanın bu
Android sürümünde var olduğunu göstermek içindir; ölçülen araçlar bunları görmez (ADR 0098).
"""

from __future__ import annotations

import sys
import time
from collections.abc import Callable
from typing import Any

import uiautomator2 as u2


def tikla(d: Any, **secici: Any) -> None:
    d(**secici).click(timeout=10)
    time.sleep(2)


def anki_kart(d: Any, paket: str) -> None:
    """Boş koleksiyonda deste listelenmez: önce bir kart eklenir."""
    tikla(d, resourceId=f"{paket}:id/fab_main")
    tikla(d, resourceId=f"{paket}:id/add_note_action")
    d(resourceId=f"{paket}:id/id_note_editText")[0].set_text("on")
    tikla(d, resourceId=f"{paket}:id/action_save")
    for _ in range(4):
        if d(resourceId=f"{paket}:id/fab_main").exists:
            break
        d.press("back")
        time.sleep(2)


def anki_9164(d: Any, paket: str) -> None:
    anki_kart(d, paket)
    d(resourceId=f"{paket}:id/deckpicker_name")[0].click(timeout=10)
    time.sleep(3)
    d.press("volume_up")


def anki_10687(d: Any, paket: str) -> None:
    anki_kart(d, paket)
    d(resourceId=f"{paket}:id/deckpicker_name")[0].long_click()
    time.sleep(2)
    tikla(d, text="Deck options")


def _indirilenler(d: Any, paket: str) -> None:
    if not d(text="gz.tar.gz").exists:
        tikla(d, resourceId=f"{paket}:id/firstline", text="Download")


def _menu(d: Any, paket: str, dosya: str) -> None:
    dugme = f'*[@resource-id="{paket}:id/properties"]'
    satir = f'//*[@text="{dosya}"]/ancestor::android.widget.RelativeLayout[.//{dugme}][1]'
    d.xpath(f"{satir}//{dugme}").click(timeout=10)
    time.sleep(2)


def amaze_2647(d: Any, paket: str) -> None:
    _indirilenler(d, paket)
    _menu(d, paket, "gz.tar.gz")
    tikla(d, text="Extract")


def amaze_2736(d: Any, paket: str) -> None:
    """Ayarlar ekranı yeniden kurulunca eldeki sayfa null kalır; ardından yukarı düğmesi."""
    d.app_start(
        paket, "com.amaze.filemanager.ui.activities.MainActivity", stop=True
    )  # LeakCanary da açılabiliyor
    time.sleep(6)
    tikla(d, description="Navigate up")
    for _ in range(4):
        if d(text="Settings").exists:
            break
        d.swipe(0.3, 0.8, 0.3, 0.3)
        time.sleep(1)
    tikla(d, text="Settings")
    for yon in ("left", "natural"):
        d.set_orientation(yon)
        time.sleep(3)
        if d(description="Navigate up").exists:
            tikla(d, description="Navigate up")


def amaze_3207(d: Any, paket: str) -> None:
    """Uzun sonuç listesi kaydırılır, geri dönülüp yeniden aranır."""
    for metin in ("a", "data"):
        tikla(d, resourceId=f"{paket}:id/search")
        d(resourceId=f"{paket}:id/search_edit_text").set_text(metin)
        d.press("enter")
        time.sleep(5)
        for yon in ("up", "up", "down"):
            d.swipe_ext(yon, 0.8)
        d.press("back")
        time.sleep(2)


def amaze_3333(d: Any, paket: str) -> None:
    """Seçim açıkken dosya çıkarılır, süren iş ekranına geçilir: liste sekme yokken yenilenir."""
    _indirilenler(d, paket)
    buyuk = "android-studio-2020.3.1.22-windows.zip"
    d(text="gz.tar.gz").long_click()
    time.sleep(1)
    d(text=buyuk).click()
    _menu(d, paket, buyuk)
    d(text="Extract").click(timeout=10)
    d.open_notification()
    time.sleep(1)
    if d(textContains="xtract").exists:
        d(textContains="xtract")[0].click()
    time.sleep(8)


def expenses_giris(d: Any, paket: str) -> None:
    """İlk açılıştaki tanıtım ekranları."""
    for _ in range(6):
        for ad in ("suw_navbar_next", "suw_navbar_done"):
            if d(resourceId=f"{paket}:id/{ad}").exists:
                tikla(d, resourceId=f"{paket}:id/{ad}")
                break
        else:
            break
    time.sleep(3)


def expenses_744(d: Any, paket: str) -> None:
    expenses_giris(d, paket)
    tikla(d, resourceId=f"{paket}:id/MANAGE_TEMPLATES_COMMAND")
    tikla(d, resourceId=f"{paket}:id/CREATE_COMMAND")
    d(resourceId=f"{paket}:id/Title").set_text("test")
    d(resourceId=f"{paket}:id/AmountEditText").set_text("555")
    d.xpath(f'//*[@resource-id="{paket}:id/PlanRow"]/android.view.ViewGroup[1]').click(timeout=10)
    tikla(d, text="Daily")
    tikla(d, resourceId=f"{paket}:id/CREATE_COMMAND")
    tikla(d, resourceId=f"{paket}:id/PLANNER_COMMAND")
    d.xpath(f'//*[@resource-id="{paket}:id/recycler_view"]/android.widget.FrameLayout[1]').long_click()
    time.sleep(2)
    d.press("home")


def expenses_825(d: Any, paket: str) -> None:
    expenses_giris(d, paket)
    tikla(d, description="More options")
    tikla(d, text="Settings")
    tikla(d, text="Categories")
    tikla(d, resourceId=f"{paket}:id/SETUP_CATEGORIES_DEFAULT_COMMAND")
    tikla(d, resourceId=f"{paket}:id/SEARCH_COMMAND")
    d(resourceId=f"{paket}:id/search_src_text").set_text("car")
    time.sleep(2)
    d(resourceId=f"{paket}:id/label", text="Car").long_click()
    time.sleep(2)
    tikla(d, description="More options")
    tikla(d, text="Move")
    tikla(d, text="Care")


ADIMLAR: dict[str, Callable[[Any, str], None]] = {
    "2647": amaze_2647,
    "2736": amaze_2736,
    "3207": amaze_3207,
    "3333": amaze_3333,
    "9164": anki_9164,
    "10687": anki_10687,
    "744": expenses_744,
    "825": expenses_825,
}


def main() -> int:
    hata, paket = sys.argv[1:3]
    if hata not in ADIMLAR:
        print(f"#{hata}: ek adım yok")
        return 0
    d = u2.connect()
    d.app_start(paket, stop=True)
    time.sleep(6)
    try:
        ADIMLAR[hata](d, paket)
    finally:
        time.sleep(4)
        print(d.app_current())
        with open(sys.argv[3], "w", encoding="utf-8") as f:
            f.write(d.dump_hierarchy())
    return 0


if __name__ == "__main__":
    sys.exit(main())
