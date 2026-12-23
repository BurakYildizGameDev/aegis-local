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
    "CFBundlePackageType": "APPL", "CFBundleVersion": "1", "CFBundleShortVersionString": "1", "MinimumOSVersion": "15.0", "UILaunchScreen": {}, "CFBundleURLTypes": [{"CFBundleURLSchemes": ["aegisdeney"]}]}))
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


timed("WDA hazır", start_wda)
S = wda("POST", "/session", {"capabilities": {"alwaysMatch": {}}})
s = S["sessionId"]
say("oturum (uygulamasız)", str(S)[:300])
say("ayar", str(wda("POST", f"/session/{s}/appium/settings", {"settings": {"waitForIdleTimeout": 0, "animationCoolOffTimeout": 0}}))[:200])
Path("cikti").mkdir(exist_ok=True)
import signal


def launch():
    out = sh("xcrun", "simctl", "launch", "--terminate-running-process", f"--stdout={os.getcwd()}/cikti/out.txt", f"--stderr={os.getcwd()}/cikti/err.txt", udid, APP)
    return int(out.rsplit(":", 1)[1])


def alive(pid):
    try:
        os.kill(pid, 0); return True
    except ProcessLookupError:
        return False


pid = timed("simctl launch", launch)
say("pid canlı", alive(pid))
time.sleep(2)
say("ps", sh("ps", "-o", "pid,rss,time,%cpu,comm", "-p", str(pid)))
say("etkin uygulama", wda("GET", "/wda/activeAppInfo").get("value"))
many("etkin uygulama", lambda: wda("GET", "/wda/activeAppInfo"))
many("ağaç", lambda: wda("GET", "/source?format=json"))
many("dokunma (beklemesiz)", lambda: wda("POST", f"/session/{s}/wda/tap", {"x": 200, "y": 700}))
W3C = {"actions": [{"type": "pointer", "id": "f", "parameters": {"pointerType": "touch"}, "actions": [
    {"type": "pointerMove", "duration": 0, "x": 200, "y": 700}] + [a for _ in range(10) for a in (
    {"type": "pointerDown", "button": 0}, {"type": "pause", "duration": 10}, {"type": "pointerUp", "button": 0}, {"type": "pause", "duration": 40})]}]}
timed("W3C 10 dokunuş", lambda: say("  yanıt", str(wda("POST", f"/session/{s}/actions", W3C))[:200]))


def el(ident):
    v = wda("POST", f"/session/{s}/element", {"using": "accessibility id", "value": ident})["value"]
    return list(v.values())[0]


def tap(ident):
    r = wda("GET", f"/session/{s}/element/{el(ident)}/rect")["value"]
    wda("POST", f"/session/{s}/wda/tap", {"x": r["x"] + r["width"] / 2, "y": r["y"] + r["height"] / 2})


def screen_texts():
    return [l for l in json.dumps(wda("GET", "/source?format=json"), ensure_ascii=False).split('"label": ')[1:]][:12]


b = el("not")
timed("yazma 20", lambda: wda("POST", f"/session/{s}/element/{b}/value", {"value": list("Merhaba"), "frequency": 1000}))
Path("cikti/klavye.json").write_text(json.dumps(wda("GET", "/source?format=json"), ensure_ascii=False, indent=1))
say("klavye kapat", str(wda("POST", f"/session/{s}/wda/keyboard/dismiss", {}))[:200])
say("geri okuma", wda("GET", f"/session/{s}/element/{b}/attribute/value").get("value"))
timed("openurl", lambda: say("  kod", sh("xcrun", "simctl", "openurl", udid, "aegisdeney://a", check=False)))
time.sleep(2)
Path("cikti/openurl.json").write_text(json.dumps(wda("GET", "/source?format=json"), ensure_ascii=False, indent=1))
say("openurl sonrası", wda("GET", "/wda/activeAppInfo").get("value"))
say("uyarı metni", str(wda("GET", f"/session/{s}/alert/text"))[:200])
say("uyarı kabul", str(wda("POST", f"/session/{s}/alert/accept", {}))[:200])
timed("arka plan", lambda: wda("POST", "/wda/homescreen", {}))
say("arka planda", wda("GET", "/wda/activeAppInfo").get("value"))
timed("öne", lambda: say("  ", str(wda("POST", f"/session/{s}/wda/apps/activate", {"bundleId": APP}))[:200]))
say("aynı pid", alive(pid))
base = Path.home() / "Library/Logs/CoreSimulator" / udid
say("coresim log", [p.name for p in base.glob("*")] if base.exists() else None)
reports = Path.home() / "Library/Logs/DiagnosticReports"
for kind in ("cokme", "native"):
    before = set(reports.glob("*.ips"))
    stream = subprocess.Popen(["xcrun", "simctl", "spawn", udid, "log", "stream", "--style", "ndjson", "--predicate", f'eventMessage CONTAINS "{APP}" AND (process == "launchd_sim" OR process == "SpringBoard" OR process == "runningboardd")'], stdout=open(f"cikti/olum-{kind}.txt", "w"))
    time.sleep(3)
    t = time.monotonic()
    tap(kind)
    say(f"{kind} dokunma döndü", f"{time.monotonic() - t:.2f}")
    while alive(pid) and time.monotonic() - t < 30:
        time.sleep(.02)
    say(f"{kind} süreç öldü", f"{time.monotonic() - t:.2f} sn")
    time.sleep(1)
    say("  stderr", Path("cikti/err.txt").read_text(errors="replace")[-1500:])
    while time.monotonic() - t < 90 and not (new := [p.name for p in set(reports.glob("*.ips")) - before if p.name.startswith("Deney")]):
        time.sleep(.2)
    say("  rapor", f"{time.monotonic() - t:.1f} sn {new}")
    stream.terminate()
    say("  olum log", [json.loads(l).get("eventMessage", "")[:260] for l in Path(f"cikti/olum-{kind}.txt").read_text().splitlines() if l.startswith("{") and ("exit" in l.lower() or "signal" in l.lower() or "SIG" in l)][:6])
    pid = launch(); time.sleep(2)
print(sh("bash", "-c", "log show --last 5m --predicate 'process == \"launchd_sim\"' --style compact | grep -i 'exited' | tail -5 || true"))
say("izin", sh("xcrun", "simctl", "privacy", udid, "grant", "all", APP, check=False))
say("veri", sorted(p.name for p in Path(sh("xcrun", "simctl", "get_app_container", udid, APP, "data").strip()).iterdir()))
timed("sonlandır", lambda: sh("xcrun", "simctl", "terminate", udid, APP))
timed("kaldır", lambda: sh("xcrun", "simctl", "uninstall", udid, APP))
timed("kur", lambda: sh("xcrun", "simctl", "install", udid, str(app)))
timed("cihaz sil", lambda: (sh("xcrun", "simctl", "shutdown", udid), sh("xcrun", "simctl", "delete", udid)))
