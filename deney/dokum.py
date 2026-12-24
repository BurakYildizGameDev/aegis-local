"""Araç çalışırken yığında olmayan Activity görülürse GC yapar, sürüyorsa bellek dökümü alır (en çok 2)."""

import re
import subprocess
import sys
import time
from pathlib import Path

paket, dizin = sys.argv[1], Path(sys.argv[2])


def sh(*a, sure=40):
    try:
        return subprocess.run(["adb", "shell", *a], capture_output=True, text=True, timeout=sure).stdout
    except subprocess.TimeoutExpired:
        return ""


def olc():
    m = re.search(r"Activities:\s+(\d+)", sh("dumpsys", "meminfo", paket))
    if not m:
        return None
    satir = re.findall(r"Hist\s+#\d+: ActivityRecord\{\S+ u\d+ ([\w.]+)/", sh("dumpsys", "activity", "activities"))
    return int(m[1]), satir.count(paket)


alinan, son = 0, 0.0
while not (dizin / "dur").exists():
    time.sleep(5)
    o = olc()
    print(round(time.time()), o, flush=True)
    if o is None or o[0] - o[1] < 2 or alinan >= 2 or time.time() - son < 25:
        continue
    pid = sh("pidof", paket).split()
    if not pid:
        continue
    sh("su", "0", "kill", "-10", pid[0])
    time.sleep(6)
    if (o := olc()) is None or o[0] - o[1] < 2 or sh("pidof", paket).split() != pid:
        print("geçiciydi", o, flush=True)
        continue
    uzak = f"/data/local/tmp/d{alinan}.hprof"
    print("döküm", o, sh("am", "dumpheap", "-g", pid[0], uzak), flush=True)
    boy = -1
    for _ in range(20):
        time.sleep(1.5)
        yeni = sh("stat", "-c", "%s", uzak).strip()
        if yeni == boy and yeni not in ("", "0"):
            break
        boy = yeni
    subprocess.run(["adb", "pull", uzak, str(dizin / f"d{alinan}.hprof")], check=False)
    alinan, son = alinan + 1, time.time()
