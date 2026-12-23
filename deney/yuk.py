"""Simülatör açıldıktan sonra Mac'in yükü, belleği ve WebDriverAgent gecikmesi (8 dk)."""
import json, os, plistlib, subprocess, threading, time, urllib.request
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
app = Path("cikti/Don.app"); app.mkdir(parents=True)
sdk = sh("xcrun", "--sdk", "iphonesimulator", "--show-sdk-path").strip()
sh("xcrun", "clang", "-target", "arm64-apple-ios15.0-simulator", "-isysroot", sdk, "-fobjc-arc", "-framework", "UIKit", "-framework", "Foundation", "deney/don.m", "-o", str(app / "Don"))
(app / "Info.plist").write_bytes(plistlib.dumps({"CFBundleExecutable": "Don", "CFBundleIdentifier": "test.don", "CFBundleName": "Don", "CFBundlePackageType": "APPL", "CFBundleVersion": "1", "MinimumOSVersion": "15.0", "UILaunchScreen": {}}))
sh("codesign", "-s", "-", str(app)); sh("xcrun", "simctl", "install", udid, str(app))
runner = next(Path("wda").rglob("*Runner.app")); sh("xcrun", "simctl", "install", udid, str(runner))
bid = plistlib.loads((runner / "Info.plist").read_bytes())["CFBundleIdentifier"]
sh("xcrun", "simctl", "launch", udid, bid, env={"SIMCTL_CHILD_USE_PORT": "8100"})
while isinstance(wda("/status", 3), str): time.sleep(.5)
print(f"[{time.monotonic() - T0:5.0f}] WDA hazır", flush=True)
sh("xcrun", "simctl", "launch", udid, "test.don")
olcum = []
def gecikme():
    while time.monotonic() - T0 < 540:
        an = time.monotonic() - T0
        olcum.append((an, wda("/wda/activeAppInfo"), wda("/source?format=json"), wda("/screenshot")))
        time.sleep(2)
th = threading.Thread(target=gecikme, daemon=True); th.start()
while time.monotonic() - T0 < 540:
    an = time.monotonic() - T0
    top = sh("ps", "-Aro", "%cpu=,rss=,comm=", check=False).splitlines()[:6]
    yazi = "; ".join(f"{p.split()[0]}% {int(p.split()[1]) // 1024}MB {p.split(None, 2)[2].rsplit('/', 1)[-1]}" for p in top)
    yuk = sh("sysctl", "-n", "vm.loadavg").split()[1]
    takas = sh("sysctl", "-n", "vm.swapusage").split()
    bos = [l for l in sh("vm_stat").splitlines() if l.startswith(("Pages free", "Swapouts", "Swapins"))]
    son = [o for o in olcum if o[0] > an - 25]
    print(f"[{an:5.0f}] yük {yuk} takas {takas[5]} {[b.split()[-1] for b in bos]} | gecikme {[o[1:] for o in son[-2:]]} | {yazi}", flush=True)
    time.sleep(15)
th.join(100)
