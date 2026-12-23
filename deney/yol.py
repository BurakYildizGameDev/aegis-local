"""simctl --stderr hangi klasörlerde çalışıyor? İstisna metni ne zaman dosyada?"""
import json, os, plistlib, subprocess, tempfile, time
from pathlib import Path

def sh(*a, env=None): return subprocess.run(a, capture_output=True, text=True, check=True, env={**os.environ, **(env or {})}).stdout
def alive(p):
    try: os.kill(p, 0); return True
    except ProcessLookupError: return False

rt = [r for r in json.loads(sh("xcrun", "simctl", "list", "runtimes", "-j"))["runtimes"] if r["isAvailable"] and "iOS" in r["name"]][-1]
kind = next(d["identifier"] for d in rt["supportedDeviceTypes"] if "iPhone" in d["name"])
udid = sh("xcrun", "simctl", "create", "yol", kind, rt["identifier"]).strip()
sh("xcrun", "simctl", "bootstatus", udid, "-b"); print("açıldı", rt["name"], flush=True)
app = Path("cikti/Don.app"); app.mkdir(parents=True)
sdk = sh("xcrun", "--sdk", "iphonesimulator", "--show-sdk-path").strip()
sh("xcrun", "clang", "-target", "arm64-apple-ios15.0-simulator", "-isysroot", sdk, "-fobjc-arc", "-framework", "UIKit", "-framework", "Foundation", "deney/don.m", "-o", str(app / "Don"))
(app / "Info.plist").write_bytes(plistlib.dumps({"CFBundleExecutable": "Don", "CFBundleIdentifier": "test.don", "CFBundleName": "Don", "CFBundlePackageType": "APPL", "CFBundleVersion": "1", "MinimumOSVersion": "15.0", "UILaunchScreen": {}}))
sh("codesign", "-s", "-", str(app)); sh("xcrun", "simctl", "install", udid, str(app))
gecici = Path(tempfile.mkdtemp()).resolve()
derin = gecici / "pytest-of-runner" / "pytest-0" / "kosu0" / "tmp" / "ios"; derin.mkdir(parents=True)
is_ = Path.cwd() / "cikti" / "is"; is_.mkdir()
ptmp = Path(tempfile.mkdtemp(dir="/tmp")).resolve()
ev = Path(tempfile.mkdtemp(dir=Path.home())).resolve()
for tur in (1, 2):
    for ad, klasor in {"is": is_, "var-folders": gecici, "derin": derin, "tmp": ptmp, "ev": ev}.items():
        yol = klasor / f"{tur}.err.txt"
        r = subprocess.run(["xcrun", "simctl", "launch", "--terminate-running-process", f"--stdout={klasor / f'{tur}.out.txt'}", f"--stderr={yol}", udid, "test.don"], capture_output=True, text=True, env={**os.environ, "SIMCTL_CHILD_AT": "1"})
        if r.returncode: print(tur, ad, "BAŞLAMADI", r.stderr[-300:], flush=True); continue
        pid = int(r.stdout.rsplit(":", 1)[1]); t = time.monotonic()
        while alive(pid) and time.monotonic() - t < 30: time.sleep(.02)
        oldu = time.monotonic(); gorunen = None
        while time.monotonic() - oldu < 8:
            if yol.exists() and "Terminating app" in yol.read_text(errors="replace"): gorunen = time.monotonic() - oldu; break
            time.sleep(.05)
        print(tur, ad, f"öldü {oldu - t:.1f} sn; istisna metni: {gorunen}; dosya: {yol.stat().st_size if yol.exists() else 'YOK'}", yol, flush=True)
