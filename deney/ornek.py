"""Ana iş parçacığı yığını en hızlı nasıl alınır?"""
import json, os, plistlib, subprocess, time
from pathlib import Path

T0 = time.monotonic()
def say(*a): print(f"[{time.monotonic() - T0:6.1f}]", *a, flush=True)
def sh(*a, env=None): return subprocess.run(a, capture_output=True, text=True, check=True, env={**os.environ, **(env or {})}).stdout
def timed(name, argv, limit=100):
    t = time.monotonic()
    try:
        r = subprocess.run(argv, capture_output=True, text=True, timeout=limit)
        out = r.stdout + r.stderr
    except subprocess.TimeoutExpired as e:
        out = "ZAMAN ASIMI " + str((e.stdout or b"")[-300:]) + str((e.stderr or b"")[-300:])
    say(name, f"{time.monotonic() - t:.1f} sn, {len(out)} harf, donma={'donma]' in out}, bekliyor={'__CFRunLoopServiceMachPort' in out}")
    return out

rt = [r for r in json.loads(sh("xcrun", "simctl", "list", "runtimes", "-j"))["runtimes"] if r["isAvailable"] and "iOS" in r["name"]][-1]
kind = next(d["identifier"] for d in rt["supportedDeviceTypes"] if "iPhone" in d["name"])
udid = sh("xcrun", "simctl", "create", "don", kind, rt["identifier"]).strip()
sh("xcrun", "simctl", "bootstatus", udid, "-b"); say("açıldı", rt["name"])
app = Path("cikti/Don.app"); app.mkdir(parents=True)
sdk = sh("xcrun", "--sdk", "iphonesimulator", "--show-sdk-path").strip()
sh("xcrun", "clang", "-target", "arm64-apple-ios15.0-simulator", "-isysroot", sdk, "-fobjc-arc", "-framework", "UIKit", "-framework", "Foundation", "deney/don.m", "-o", str(app / "Don"))
(app / "Info.plist").write_bytes(plistlib.dumps({"CFBundleExecutable": "Don", "CFBundleIdentifier": "test.don", "CFBundleName": "Don", "CFBundlePackageType": "APPL", "CFBundleVersion": "1", "MinimumOSVersion": "15.0", "UILaunchScreen": {}}))
sh("codesign", "-s", "-", str(app)); sh("xcrun", "simctl", "install", udid, str(app))
def launch(env): return sh("xcrun", "simctl", "launch", "--terminate-running-process", udid, "test.don", env=env).rsplit(":", 1)[1].strip()
WAYS = {
    "sample": lambda p: ["sample", p, "1"],
    "sample -mayDie": lambda p: ["sample", p, "1", "-mayDie"],
    "sample 100ms": lambda p: ["sample", p, "1", "100"],
    "lldb": lambda p: ["xcrun", "lldb", "--no-lldbinit", "-b", "-p", p, "-o", "thread backtrace -c 40", "-o", "detach"],
}
for durum, env in (("donmuş", {"SIMCTL_CHILD_DON": "1"}), ("boşta", {})):
    pid = launch(env); time.sleep(6)
    for tur in (1, 2):
        for ad, komut in WAYS.items():
            out = timed(f"{durum} {tur} {ad}", komut(pid))
            Path(f"cikti/{durum}-{tur}-{ad.replace(' ', '')}.txt").write_text(out)
