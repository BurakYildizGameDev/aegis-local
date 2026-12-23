"""Metin girişinin hangi adımı ne kadar sürüyor; 0,3 sn bekleme yerine odağı doğrulamak güvenli mi?"""
import json, os, statistics, plistlib, subprocess, threading, time, urllib.error, urllib.request
from pathlib import Path

def sh(*a, env=None, check=True): return subprocess.run(a, capture_output=True, text=True, check=check, env={**os.environ, **(env or {})}).stdout
def wda(path, limit=100):
    t = time.monotonic()
    try: urllib.request.urlopen("http://127.0.0.1:8100" + path, timeout=limit).read()
    except Exception as e: return f"{type(e).__name__}@{time.monotonic() - t:.0f}"
    return round(time.monotonic() - t, 2)

print("makine", sh("sysctl", "-n", "hw.ncpu", "hw.memsize").split(), flush=True)
rt = [r for r in json.loads(sh("xcrun", "simctl", "list", "runtimes", "-j"))["runtimes"] if r["isAvailable"] and "iOS" in r["name"]][-1]
kind = next(d["identifier"] for d in rt["supportedDeviceTypes"] if "iPhone" in d["name"])
udid = sh("xcrun", "simctl", "create", "yuk", kind, rt["identifier"]).strip()
sh("xcrun", "simctl", "bootstatus", udid, "-b"); T0 = time.monotonic(); print("açıldı", rt["name"], flush=True)
sh("bash", "test-targets/ios/surucu/derle.sh", "hedef")
sh("xcrun", "simctl", "install", udid, "hedef/duzgun/AegisNotlar.app")
runner = next(Path("wda").rglob("*Runner.app")); sh("xcrun", "simctl", "install", udid, str(runner))
bid = plistlib.loads((runner / "Info.plist").read_bytes())["CFBundleIdentifier"]
sh("xcrun", "simctl", "launch", udid, bid, env={"SIMCTL_CHILD_USE_PORT": "8100"})
while isinstance(wda("/status", 3), str): time.sleep(.5)
print(f"[{time.monotonic() - T0:5.0f}] WDA hazır", flush=True)
sh("xcrun", "simctl", "launch", udid, "test.aegis.notlar")

def istek(method, path, body=None):
    r = urllib.request.Request("http://127.0.0.1:8100" + path, method=method, data=None if body is None else json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(r, timeout=120) as y: return json.load(y)
    except urllib.error.HTTPError as e: return json.loads(e.read() or b"{}")
def olc(ad, fn, n=8):
    ts, son = [], None
    for _ in range(n):
        t = time.monotonic(); son = fn(); ts.append(time.monotonic() - t)
    print(f"[{time.monotonic() - T0:5.0f}] {ad}: ortanca {statistics.median(ts):.2f}  en az {min(ts):.2f}  en çok {max(ts):.2f}", flush=True)
    return son
s = istek("POST", "/session", {"capabilities": {"alwaysMatch": {}}})["sessionId"]
S = f"/session/{s}"
istek("POST", S + "/appium/settings", {"settings": {"waitForIdleTimeout": 0, "animationCoolOffTimeout": 0}})
def dugum(k, out=None):
    out = [] if out is None else out; out.append(k); [dugum(c, out) for c in k.get("children") or ()]; return out
def ogrenci(kimlik):
    for k in dugum(istek("GET", "/source?format=json")["value"]):
        if k.get("rawIdentifier") == kimlik:
            import re; x, y, w, h = map(float, re.findall(r"-?[\d.]+", k["frame"])); return {"x": int(x + w / 2), "y": int(y + h / 2)}

def yuk(): return float(sh("sysctl", "-n", "vm.loadavg").split()[1])
son = time.monotonic() + 360
while yuk() >= 150 and time.monotonic() < son: time.sleep(10)
print(f"[{time.monotonic() - T0:5.0f}] yük {yuk()}", flush=True)
istek("POST", S + "/wda/tap", ogrenci("hesap")); time.sleep(2)
E, P, BOS = ogrenci("eposta"), ogrenci("parola"), {"x": 200, "y": 450}
print("alanlar", E, P, flush=True)
def aktif():
    v = istek("GET", S + "/element/active").get("value"); return next(iter(v.values())) if isinstance(v, dict) and "error" not in v else None
def icinde(e, p):
    r = istek("GET", f"{S}/element/{e}/rect").get("value") or {}
    return "x" in r and r["x"] <= p["x"] <= r["x"] + r["width"] and r["y"] <= p["y"] <= r["y"] + r["height"]
METIN = "aegis.example.com"
def giris(yontem, sure):
    def adim(ad, fn):
        t = time.monotonic(); v = fn(); sure.setdefault(ad, []).append(time.monotonic() - t); return v
    t0 = time.monotonic()
    adim("dokun", lambda: istek("POST", S + "/wda/tap", E))
    if yontem == "bugünkü":
        adim("bekle", lambda: time.sleep(.3)); e = adim("odak", aktif)
    else:
        def bul():
            for n in range(20):
                e = aktif()
                if e and icinde(e, E): sure.setdefault("deneme", []).append(n + 1); return e
                time.sleep(.05)
        e = adim("odak", bul)
    if not e: return "odak yok"
    adim("temizle", lambda: istek("POST", f"{S}/element/{e}/clear", {}))
    adim("yaz", lambda: istek("POST", f"{S}/element/{e}/value", {"value": list(METIN), "frequency": 1000}))
    v = adim("oku", lambda: istek("GET", f"{S}/element/{e}/attribute/value"))["value"]
    adim("boşa dokun", lambda: istek("POST", S + "/wda/tap", BOS))
    sure.setdefault("TOPLAM", []).append(time.monotonic() - t0)
    adim("sonraki ağaç", lambda: istek("GET", "/source?format=json"))
    return "doğru" if v == METIN else f"YANLIŞ {v!r}"
sureler, sonuc = {"bugünkü": {}, "doğrulamalı": {}}, {"bugünkü": [], "doğrulamalı": []}
for tur in range(15):
    for y in (("bugünkü", "doğrulamalı") if tur % 2 else ("doğrulamalı", "bugünkü")): sonuc[y].append(giris(y, sureler[y]))
for y, d in sureler.items():
    print("==", y, {k: sonuc[y].count(k) for k in set(sonuc[y])}, flush=True)
    for ad, ts in d.items(): print(f"   {ad:14} ortanca {statistics.median(ts):.2f}  en az {min(ts):.2f}  en çok {max(ts):.2f}  n={len(ts)}", flush=True)
# Yarış: E-posta odaktayken Parola'ya dokununca, beklemeden sorulan odak hangi alan?
eski = yeni = bos = 0; gec = []
for _ in range(10):
    istek("POST", S + "/wda/tap", E); time.sleep(1); istek("POST", S + "/wda/tap", P); t = time.monotonic(); e = aktif()
    if e is None: bos += 1
    elif icinde(e, P): yeni += 1
    else: eski += 1
    while not (e and icinde(e, P)) and time.monotonic() - t < 5: e = aktif()
    gec.append(round(time.monotonic() - t, 2)); time.sleep(.5)
print("yarış: yeni alan", yeni, "eski alan", eski, "odak yok", bos, "| doğru odağa kadar", gec, flush=True)
print("yük", sh("sysctl", "-n", "vm.loadavg"), flush=True)
