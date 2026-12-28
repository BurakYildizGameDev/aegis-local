"""Geçici teşhis: sistem pencerelerinin gerçek dökümü."""

import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from aegis.drivers.android import sample_files

OUT = Path(sys.argv[1])
OUT.mkdir(parents=True, exist_ok=True)


def sh(*a, timeout=60):
    try:
        r = subprocess.run(["adb", "shell", *a], capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return "ZAMAN AŞIMI"
    return r.stdout + r.stderr


def dump(name):
    xml = ""
    for _ in range(4):
        sh("uiautomator", "dump", "/sdcard/d.xml")
        xml = sh("cat", "/sdcard/d.xml")
        if "<node" in xml:
            break
        time.sleep(2)
    (OUT / f"{name}.xml").write_text(xml, encoding="utf-8")
    png = subprocess.run(["adb", "exec-out", "screencap", "-p"], capture_output=True, timeout=60).stdout
    (OUT / f"{name}.png").write_bytes(png)
    top = [x for x in sh("dumpsys", "activity", "activities").splitlines() if "ResumedActivity" in x]
    print("==", name, top[:1], flush=True)
    for m in re.finditer(r"<node [^>]*>", xml):
        g = dict(re.findall(r'([\w-]+)="([^"]*)"', m[0]))
        if g.get("resource-id") or g.get("text") or g.get("content-desc") or g.get("clickable") == "true":
            print("  ", g["class"].split(".")[-1], g["resource-id"], repr(g["text"][:50]),
                  repr(g["content-desc"][:60]), "tık" if g["clickable"] == "true" else "",
                  "" if g["enabled"] == "true" else "KAPALI", g["bounds"], flush=True)
    return xml


def tap_first(xml, pattern):
    for m in re.finditer(r"<node [^>]*>", xml):
        if re.search(pattern, m[0]):
            x1, y1, x2, y2 = map(int, re.search(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", m[0]).groups())
            sh("input", "tap", str((x1 + x2) // 2), str((y1 + y2) // 2))
            return True
    return False


with tempfile.TemporaryDirectory() as tmp:
    for n, data in sample_files.contents().items():
        p = Path(tmp) / n
        p.write_bytes(data)
        subprocess.run(["adb", "push", str(p), f"{sample_files.FOLDER}/{n}"], check=True)
        print(sh("content", "call", "--uri", "content://media", "--method", "scan_file", "--arg",
                 f"{sample_files.FOLDER}/{n}")[:200])

ME = "com.android.shell"
CASES = {
    "foto": ["-a", "android.provider.action.PICK_IMAGES", "-t", "image/*"],
    "foto-coklu": ["-a", "android.provider.action.PICK_IMAGES", "-t", "image/*",
                   "--ei", "android.provider.extra.PICK_IMAGES_MAX", "5"],
    "getcontent": ["-a", "android.intent.action.GET_CONTENT", "-t", "image/*",
                   "-c", "android.intent.category.OPENABLE"],
    "pick": ["-a", "android.intent.action.PICK", "-t", "image/*"],
    "pil": ["-a", "android.settings.REQUEST_IGNORE_BATTERY_OPTIMIZATIONS", "-d", f"package:{ME}"],
    "bt-ac": ["-a", "android.bluetooth.adapter.action.REQUEST_ENABLE"],
    "bt-gorunur": ["-a", "android.bluetooth.adapter.action.REQUEST_DISCOVERABLE"],
}
for name, args in CASES.items():
    if name.startswith("bt"):
        print(sh("svc", "bluetooth", "disable"))
        time.sleep(3)
    sh("input", "keyevent", "KEYCODE_HOME")
    print("####", name, sh("am", "start", "-W", *args)[:400], flush=True)
    time.sleep(4)
    xml = dump(name)
    if name.startswith(("foto", "getcontent", "pick")):
        if tap_first(xml, r'(icon_thumbnail|content-desc="(Photo|Media|Image)[^"]*(taken|selected|on)[^"]*")'):
            time.sleep(3)
            dump(name + "-secim")
    if name == "bt-ac":
        print("açık mı", sh("settings", "get", "global", "bluetooth_on"))
        if tap_first(xml, r'resource-id="android:id/button1"'):
            time.sleep(5)
            dump(name + "-sonra")
            print("açık mı", sh("settings", "get", "global", "bluetooth_on"))
    sh("input", "keyevent", "KEYCODE_BACK")
