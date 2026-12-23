import json, os, plistlib, statistics, subprocess, time, urllib.error, urllib.request
from pathlib import Path

APP = "test.aegis.deney"
T0 = time.monotonic()


def sh(*a, timeout=300, env=None, check=True):
    r = subprocess.run(a, capture_output=True, text=True, timeout=timeout, env={**os.environ, **(env or {})})
    if check and r.returncode:
        raise RuntimeError(f"{a}: {r.stdout[-500:]} {r.stderr[-800:]}")
    return r.stdout


def say(name, value):
    print(f"[{time.monotonic() - T0:6.1f}] {name}: {value}", flush=True)


def timed(name, fn):
    t = time.monotonic()
    out = fn()
    say(name, f"{time.monotonic() - t:.2f} sn")
    return out


def wda(method, path, body=None, timeout=60):
    req = urllib.request.Request("http://127.0.0.1:8100" + path, method=method,
                                 data=None if body is None else json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        return {"http": e.code, "value": json.loads(e.read() or b"{}").get("value")}


def many(name, fn, n=15):
    ts = []
    for _ in range(n):
        t = time.monotonic(); fn(); ts.append((time.monotonic() - t) * 1000)
    ts.sort()
    say(name, f"p50 {statistics.median(ts):.0f} ms, p95 {ts[int(n * .95) - 1]:.0f} ms, maks {ts[-1]:.0f} ms")


runtimes = [r for r in json.loads(sh("xcrun", "simctl", "list", "runtimes", "-j"))["runtimes"] if r["isAvailable"] and "iOS" in r["name"]]
say("çalışma zamanları", [r["name"] for r in runtimes])
rt = runtimes[-1]
types = [d["identifier"] for d in rt["supportedDeviceTypes"] if "iPhone" in d["name"]]
udid = sh("xcrun", "simctl", "create", "aegis", types[0], rt["identifier"]).strip()
say("cihaz", types[0])
timed("simülatör açılışı", lambda: sh("xcrun", "simctl", "bootstatus", udid, "-b", timeout=600))
app = Path("cikti/Deney.app"); app.mkdir(parents=True)
sdk = sh("xcrun", "--sdk", "iphonesimulator", "--show-sdk-path").strip()
timed("uygulama derleme", lambda: sh("xcrun", "clang", "-target", "arm64-apple-ios15.0-simulator", "-isysroot", sdk, "-fobjc-arc",
      "-framework", "UIKit", "-framework", "Foundation", "deney/main.m", "-o", str(app / "Deney")))
(app / "Info.plist").write_bytes(plistlib.dumps({"CFBundleExecutable": "Deney", "CFBundleIdentifier": APP, "CFBundleName": "Deney",
    "CFBundlePackageType": "APPL", "CFBundleVersion": "1", "CFBundleShortVersionString": "1", "MinimumOSVersion": "15.0", "UILaunchScreen": {}}))
sh("codesign", "-s", "-", str(app))
timed("uygulama kurma", lambda: sh("xcrun", "simctl", "install", udid, str(app)))
runner = next(Path("wda").rglob("*Runner.app"))
timed("WDA kurma", lambda: sh("xcrun", "simctl", "install", udid, str(runner)))
bid = plistlib.loads((runner / "Info.plist").read_bytes())["CFBundleIdentifier"]


def start_wda():
    sh("xcrun", "simctl", "launch", "--terminate-running-process", udid, bid, env={"SIMCTL_CHILD_USE_PORT": "8100"})
    for _ in range(240):
        try:
            return wda("GET", "/status", timeout=3)
        except Exception:
            time.sleep(.5)
    raise RuntimeError("WDA açılmadı")


say("WDA durumu", json.dumps(timed("WDA hazır", start_wda))[:300])
logf = open("cikti/log.txt", "w")
log = subprocess.Popen(["xcrun", "simctl", "spawn", udid, "log", "stream", "--style", "ndjson", "--predicate", 'process == "Deney"'], stdout=logf)


def session():
    return wda("POST", "/session", {"capabilities": {"alwaysMatch": {"bundleId": APP}}})["sessionId"]


s = timed("oturum + uygulama açılışı", session)
tree = wda("GET", f"/session/{s}/source?format=json")
Path("cikti/agac.json").write_text(json.dumps(tree, ensure_ascii=False, indent=1))
many("ekran ağacı (json)", lambda: wda("GET", f"/session/{s}/source?format=json"))
many("ekran ağacı (xml)", lambda: wda("GET", f"/session/{s}/source"))
many("ekran görüntüsü (WDA)", lambda: wda("GET", "/screenshot"))
many("ekran görüntüsü (simctl)", lambda: sh("xcrun", "simctl", "io", udid, "screenshot", "cikti/ekran.png"), 5)


def el(ident):
    return list(wda("POST", f"/session/{s}/element", {"using": "accessibility id", "value": ident})["value"].values())[0]


def rect(ident):
    r = wda("GET", f"/session/{s}/element/{el(ident)}/rect")["value"]
    return r["x"] + r["width"] / 2, r["y"] + r["height"] / 2


def tap(ident):
    x, y = rect(ident)
    return wda("POST", f"/session/{s}/wda/tap", {"x": x, "y": y})


x, y = rect("satir 3")
many("koordinata dokunma", lambda: wda("POST", f"/session/{s}/wda/tap", {"x": x, "y": y}), 10)
box = el("not")
timed("yazma (20 harf)", lambda: wda("POST", f"/session/{s}/element/{box}/value", {"value": list("Merhaba dünya ĞÜŞİ!!")}))
timed("temizleme", lambda: wda("POST", f"/session/{s}/element/{box}/clear"))
timed("yazma (1000 harf)", lambda: wda("POST", f"/session/{s}/element/{box}/value", {"value": list("a" * 1000), "frequency": 1000}, timeout=120))
timed("temizleme 1000", lambda: wda("POST", f"/session/{s}/element/{box}/clear"))
wda("POST", f"/session/{s}/element/{box}/value", {"value": list("Selam ĞÜŞİ")})
tap("kaydet")
say("kaydetme sonucu", wda("GET", f"/session/{s}/element/{el('etiket')}/text").get("value"))
timed("döndürme", lambda: say("  yanıt", wda("POST", f"/session/{s}/orientation", {"orientation": "LANDSCAPE"})))
wda("POST", f"/session/{s}/orientation", {"orientation": "PORTRAIT"})
reports = Path.home() / "Library/Logs/DiagnosticReports"
for kind in ("cokme", "native"):
    before = set(reports.glob("*.ips"))
    t = time.monotonic()
    tap(kind)
    new = set()
    while not new and time.monotonic() - t < 60:
        new = {p for p in reports.glob("*.ips") if p not in before and p.name.startswith("Deney")}
        time.sleep(.2)
    say(f"{kind}: çökme raporu", f"{time.monotonic() - t:.1f} sn, {[p.name for p in new]}")
    for p in new:
        time.sleep(1)
        head, _, body = p.read_text().partition("\n")
        d = json.loads(body)
        Path(f"cikti/{kind}.ips").write_text(p.read_text())
        say("  içerik", {k: d.get(k) for k in ("exception", "termination", "asi", "lastExceptionBacktrace")}.__repr__()[:900])
    say("  durum", wda("GET", f"/session/{s}/wda/apps/state") if False else wda("POST", f"/session/{s}/wda/apps/state", {"bundleId": APP}).get("value"))
    timed("  yeniden açılış", lambda: sh("xcrun", "simctl", "launch", udid, APP))
    s = session()
tap("donma")
t = time.monotonic()
try:
    r = wda("GET", f"/session/{s}/source?format=json", timeout=30)
    say("donarken ağaç", f"{time.monotonic() - t:.1f} sn {str(r)[:200]}")
except Exception as e:
    say("donarken ağaç", f"{time.monotonic() - t:.1f} sn hata {e!r}")
log.terminate()
say("log satırı", sum(1 for _ in open("cikti/log.txt")))
say("log'da kayıt", "kaydedildi" in open("cikti/log.txt").read())
say("veri klasörü", bool(sh("xcrun", "simctl", "get_app_container", udid, APP, "data")))
print(sh("bash", "-c", "ps axo rss,comm | sort -rn | head -5; sysctl -n hw.memsize hw.ncpu; vm_stat | head -4"))
