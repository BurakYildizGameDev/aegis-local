"""Dokunuştan sonra ekran ne zaman ve nasıl okunmalı? Her dokunuşta rastgele bir yöntem denenir ve sonucu
2,2 sn sonra okunan (oturmuş) ekranla karşılaştırılır. Kullanım: oturma.py <paket> <deneme sayısı>"""

import json
import random
import statistics
import subprocess
import sys
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor

from aegis.drivers.android.ui import connect_u2, l1_screen_hash, parse_screen, short_activity

PAKET, SAYI = sys.argv[1], int(sys.argv[2])
rng = random.Random(7)
serial = subprocess.run(["adb", "get-serialno"], capture_output=True, text=True).stdout.strip()
d = connect_u2(serial)
print("cihaz", d.info.get("sdkInt"), d.window_size(), PAKET, flush=True)
havuz = ThreadPoolExecutor(2)


def adb(*a):
    return subprocess.run(["adb", "shell", *a], capture_output=True, text=True, timeout=40).stdout


def app():
    i = d.app_current()
    return i.get("package") or "", i.get("activity") or ""


def dump():
    return d.dump_hierarchy(compressed=False, pretty=False, max_depth=50)


def kimlik(xml, uyg):
    p = parse_screen(xml, PAKET)
    metin = tuple(sorted(f"{e.text}|{e.content_desc}|{e.checked}" for e in p.elements))
    return (uyg[0], short_activity(*uyg)), l1_screen_hash(uyg[0], short_activity(*uyg), p.elements), metin, p


def seri(bekle):
    time.sleep(bekle)
    u = app()
    return dump(), u


def paralel(bekle):
    time.sleep(bekle)
    f = havuz.submit(app)
    x = dump()
    return x, f.result()


def durulma():
    """Art arda iki ağaç aynı olana dek (en çok 5 okuma)."""
    time.sleep(0.1)
    once = None
    for _ in range(5):
        f = havuz.submit(app)
        x = dump()
        u = f.result()
        k = kimlik(x, u)[:3]
        if k == once:
            break
        once = k
    return x, u


def bellek():
    adb("pidof", PAKET)
    app()
    adb("dumpsys", "meminfo", PAKET)


def bellek_sonra():
    time.sleep(0.3)
    bellek()
    return seri(0)


def bellek_icinde():
    t = time.monotonic()
    bellek()
    return seri(max(0.0, 0.3 - (time.monotonic() - t)))


YONTEM = {
    "seri 300 (bugün)": lambda: seri(0.3),
    "paralel 300": lambda: paralel(0.3),
    "paralel 200": lambda: paralel(0.2),
    "durulma": durulma,
    "bellek sonra (bugün)": bellek_sonra,
    "bellek bekleme içinde": bellek_icinde,
}


def baslat():
    adb("am", "force-stop", PAKET)
    adb("monkey", "-p", PAKET, "-c", "android.intent.category.LAUNCHER", "1")
    time.sleep(4)


sure, sonuc, denenen = defaultdict(list), defaultdict(Counter), Counter()
tek = {"app": [], "dump": []}
for _ in range(20):
    t = time.monotonic(); app(); tek["app"].append(time.monotonic() - t)
    t = time.monotonic(); dump(); tek["dump"].append(time.monotonic() - t)
baslat()
son = time.monotonic() + 40 * 60
sira = []
n = 0
while n < SAYI and time.monotonic() < son:
    try:
        uyg = app()
        if uyg[0] != PAKET:
            d.press("back"); time.sleep(1)
            if app()[0] != PAKET:
                baslat()
            continue
        pencere, h0, m0, p = kimlik(dump(), uyg)
        aday = [e for e in p.elements if e.clickable and e.enabled and not e.editable and e.attributes.get("package") == PAKET]
        if not aday or rng.random() < 0.12:
            d.press("back"); time.sleep(1.2); continue
        anahtar = lambda e: (h0, e.locator.resource_id, e.locator.content_desc, e.locator.structural_path)
        az = min(denenen[anahtar(e)] for e in aday)
        hedef = rng.choice([e for e in aday if denenen[anahtar(e)] == az])
        denenen[anahtar(hedef)] += 1
        if not sira:
            sira = list(YONTEM); rng.shuffle(sira)
        ad = sira.pop()
        d.click(*hedef.bounds.center)
        t = time.monotonic()
        x, u = YONTEM[ad]()
        gecen = time.monotonic() - t
        time.sleep(2.2)
        ru = app(); rp = kimlik(dump(), ru); k = kimlik(x, u)
        n += 1
        sure[ad].append(gecen)
        degisti = rp[:2] != (pencere, h0) or rp[2] != m0
        s = sonuc[ad]
        s["n"] += 1
        if degisti:
            s["degisti"] += 1
            s["pencere yanlış"] += k[0] != rp[0]
            s["ekran kimliği yanlış"] += k[1] != rp[1]
            s["metin eksik"] += k[2] != rp[2]
            s["hâlâ eski ekran"] += k[1] == h0 and k[2] == m0
    except Exception as exc:
        print("hata", type(exc).__name__, str(exc)[:120], flush=True)
        baslat()
for ad, ts in tek.items():
    print(f"tek {ad}: ortanca {statistics.median(ts):.3f} p95 {sorted(ts)[-2]:.3f}")
for ad in YONTEM:
    if sure[ad]:
        print(f"{ad:24} ortanca {statistics.median(sure[ad]):.3f} ort {statistics.mean(sure[ad]):.3f} {dict(sonuc[ad])}")
print("JSON", json.dumps({"paket": PAKET, "tek": tek, "sure": sure, "sonuc": sonuc}, ensure_ascii=False))
