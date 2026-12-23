"""Not uygulamasında hangi WebDriverAgent isteği ne kadar sürüyor?"""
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
print("yük için bekleniyor", flush=True); time.sleep(240)
def dugum(k, out=None):
    out = [] if out is None else out; out.append(k); [dugum(c, out) for c in k.get("children") or ()]; return out
def ogrenci(kimlik):
    for k in dugum(istek("GET", "/source?format=json")["value"]):
        if k.get("rawIdentifier") == kimlik:
            import re; x, y, w, h = map(float, re.findall(r"-?[\d.]+", k["frame"])); return {"x": int(x + w / 2), "y": int(y + h / 2)}
def kaynaklar(ekran):
    HARIC = {"hepsi": "", "accessible": "accessible", "customActions": "customActions", "visible": "visible", "acc+cus": "accessible,customActions", "is-adlari": "isAccessible,customActions",
             "acc+cus+vis": "accessible,customActions,visible", "coklu": "accessible,customActions,minValue,maxValue,nativeAccessibilityElement,traits"}
    for ad, h in HARIC.items():
        v = olc(f"{ekran} ağaç -{ad}", lambda: istek("GET", "/source?format=json" + (f"&excluded_attributes={h}" if h else "")))["value"]
        d = dugum(v); print("      ", len(d), "düğüm; alanlar", sorted({a for k in d for a in k}), flush=True)
    olc(f"{ekran} ağaç xml", lambda: istek("GET", "/source?format=xml"))
kaynaklar("ana")
P = ogrenci("yeniNot"); istek("POST", S + "/wda/tap", P); time.sleep(2)
kaynaklar("not")
A = ogrenci("notBasligi"); print("alan", A, flush=True)
bos = {"x": 200, "y": 700}
olc("dokunma /wda/tap", lambda: istek("POST", S + "/wda/tap", bos))
w3c = lambda x, y: {"actions": [{"type": "pointer", "id": "p", "parameters": {"pointerType": "touch"}, "actions": [{"type": "pointerMove", "duration": 0, "x": x, "y": y}, {"type": "pointerDown", "button": 0}, {"type": "pause", "duration": 30}, {"type": "pointerUp", "button": 0}]}]}
olc("dokunma w3c", lambda: istek("POST", S + "/actions", w3c(200, 700)))
istek("POST", S + "/wda/tap", A); time.sleep(1)
el = olc("odak /element/active", lambda: istek("GET", S + "/element/active")); e = next(iter(el["value"].values())); print(el, flush=True)
olc("temizle (boş)", lambda: istek("POST", f"{S}/element/{e}/clear", {}), 5)
olc("yaz 17 harf", lambda: istek("POST", f"{S}/element/{e}/value", {"value": list("aegis.example.com"), "frequency": 1000}), 5)
olc("oku", lambda: istek("GET", f"{S}/element/{e}/attribute/value"))
olc("temizle+yaz", lambda: (istek("POST", f"{S}/element/{e}/clear", {}), istek("POST", f"{S}/element/{e}/value", {"value": list("aegis.example.com"), "frequency": 1000})), 5)
olc("/wda/keys 17 harf", lambda: istek("POST", S + "/wda/keys", {"value": list("aegis.example.com"), "frequency": 1000}), 5)
kaynaklar("klavye açık")
print("yük", sh("sysctl", "-n", "vm.loadavg"), flush=True)
