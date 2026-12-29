"""Geçici teşhis: alana dokununca `dumpsys input_method` ne söylüyor, Enter formu gönderiyor mu?"""

import re
import subprocess
import sys
import time
from pathlib import Path

OUT = Path(sys.argv[1])
APK = sys.argv[2]
OUT.mkdir(parents=True, exist_ok=True)


def sh(*a, timeout=60):
    try:
        r = subprocess.run(["adb", "shell", *a], capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return "ZAMAN AŞIMI"
    return r.stdout + r.stderr


def tree():
    for _ in range(4):
        sh("uiautomator", "dump", "/sdcard/d.xml")
        xml = sh("cat", "/sdcard/d.xml")
        if "<node" in xml:
            return [dict(re.findall(r'([\w-]+)="([^"]*)"', m[0])) for m in re.finditer(r"<node [^>]*>", xml)]
        time.sleep(2)
    return []


def tap(node):
    x1, y1, x2, y2 = map(int, re.search(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", node["bounds"]).groups())
    sh("input", "tap", str((x1 + x2) // 2), str((y1 + y2) // 2))


def top():
    lines = sh("dumpsys", "activity", "activities").splitlines()
    return [x.strip()[:140] for x in lines if "ResumedActivity" in x][:1]


def fields(name, limit=6):
    print("####", name, top(), flush=True)
    edits = [n for n in tree() if "EditText" in n.get("class", "") or n.get("class", "").endswith("AutoCompleteTextView")]
    for i, n in enumerate(edits[:limit]):
        before = sh("dumpsys", "input_method")
        started = time.monotonic()
        tap(n)
        seen = None
        for wait in (0.1, 0.2, 0.3, 0.5, 1.0):  # bilgi ne kadar sürede geliyor
            time.sleep(wait)
            after = sh("dumpsys", "input_method")
            if "mInputShown=true" in after:
                seen = round(time.monotonic() - started, 2)
                break
        (OUT / f"{name}-{i}-once.txt").write_text(before, encoding="utf-8")
        (OUT / f"{name}-{i}.txt").write_text(after, encoding="utf-8")
        print("==", name, i, n.get("resource-id"), repr(n.get("text", "")[:40]), "klavye", seen, "sn", flush=True)
        lines = after.splitlines()
        for k, line in enumerate(lines):
            if "inputType=0x" in line:
                print("   ", k, "|".join(x.strip()[:110] for x in lines[max(0, k - 1) : k + 6]), flush=True)
        sh("input", "keyevent", "KEYCODE_BACK")
        time.sleep(0.6)
        hidden = sh("dumpsys", "input_method")
        print("    kapanınca", re.findall(r"inputType=0x\w+", hidden)[:4], flush=True)
        if i + 1 < min(len(edits), limit):
            edits = [m for m in tree() if "EditText" in m.get("class", "")] or edits


def enter(name, node_pattern, text):
    for n in tree():
        if re.search(node_pattern, n.get("resource-id", "")):
            tap(n)
            time.sleep(1)
            sh("input", "text", text)
            time.sleep(0.5)
            a = {(m.get("resource-id"), m.get("text")) for m in tree()}
            sh("input", "keyevent", "KEYCODE_ENTER")
            time.sleep(2)
            b = {(m.get("resource-id"), m.get("text")) for m in tree()}
            print("ENTER", name, top(), "yeni öğeler", sorted(map(str, b - a))[:12], flush=True)
            return
    print("ENTER", name, "alan yok", flush=True)


print(sh("getprop", "ro.build.version.sdk"), sh("settings", "get", "secure", "default_input_method"))
CASES = {
    "kisi": ["-a", "android.intent.action.INSERT", "-t", "vnd.android.cursor.dir/contact"],
    "takvim": ["-a", "android.intent.action.INSERT", "-t", "vnd.android.cursor.dir/event"],
    "sms": ["-a", "android.intent.action.SENDTO", "-d", "sms:5551234"],
    "ayar-ara": ["-a", "android.settings.APP_SEARCH_SETTINGS"],
    "web": ["-a", "android.intent.action.VIEW", "-d", "about:blank"],
}
for name, args in CASES.items():
    sh("input", "keyevent", "KEYCODE_HOME")
    print(name, sh("am", "start", "-W", *args)[:300].replace("\n", " "), flush=True)
    time.sleep(5)
    fields(name)
    sh("input", "keyevent", "KEYCODE_BACK")
print(subprocess.run(["adb", "install", "-r", "-g", APK], capture_output=True, text=True).stdout)
for name, pattern, text in (("giris", "open_login|login", "demo"), ("ara", "open_search|search", "kahve"), ("not", "new_note|fab|add", "deneme")):
    sh("am", "force-stop", "com.aegis.target")
    sh("monkey", "-p", "com.aegis.target", "-c", "android.intent.category.LAUNCHER", "1")
    time.sleep(4)
    nodes = tree()
    print("ana ekran", [n.get("resource-id", "").split("/")[-1] for n in nodes if n.get("clickable") == "true"], flush=True)
    hit = next((n for n in nodes if n.get("clickable") == "true" and re.search(pattern, n.get("resource-id", ""))), None)
    if hit is None:
        print(name, "düğme yok")
        continue
    tap(hit)
    time.sleep(3)
    fields(f"hedef-{name}")
    enter(f"hedef-{name}", r"id/", text) if name != "ara" else enter("hedef-ara", r"search|query", text)
