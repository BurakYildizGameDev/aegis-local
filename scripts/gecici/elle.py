"""Geçici: bulguyu insan gibi yineler. Metin yalnız klavye girdisiyle (`adb shell input text`) yazılır."""

import re
import subprocess
import sys
import time
from pathlib import Path

import uiautomator2 as u2

PKG = "org.juanro.autumandu"
OUT = Path("elle")
OUT.mkdir(exist_ok=True)
d = u2.connect()


def sh(*args: str) -> str:
    return subprocess.run(["adb", "shell", *args], capture_output=True, text=True, timeout=60).stdout


def rid(name: str):
    return d(resourceId=f"{PKG}:id/{name}")


def fresh() -> None:
    sh("pm", "clear", PKG)
    subprocess.run(["adb", "logcat", "-b", "all", "-c"], timeout=30)
    sh("monkey", "-p", PKG, "-c", "android.intent.category.LAUNCHER", "1")
    time.sleep(5)


def crash() -> str:
    log = subprocess.run(["adb", "logcat", "-d", "-b", "crash"], capture_output=True, text=True, timeout=60).stdout
    if PKG not in log:
        return ""
    m = re.search(r"(java\.\S+(?:Exception|Error): .*)", log)
    return m.group(1).strip() if m else "çöktü"


def typed(name: str, text: str) -> None:
    rid(name).click(timeout=10)
    time.sleep(1)
    sh("input", "text", text)
    time.sleep(1)


def sync(url: str, tag: str) -> None:
    fresh()
    rid("btn_setup_sync").click(timeout=15)
    time.sleep(2)
    d.dump_hierarchy()
    if tag.endswith("1"):
        (OUT / f"{tag}-saglayici.xml").write_text(d.dump_hierarchy(), encoding="utf-8")
        d.screenshot(str(OUT / f"{tag}-saglayici.png"))
    row = d(textContains="WebDAV")
    (row if row.exists else d(className="android.widget.LinearLayout", clickable=True)).click(timeout=10)
    time.sleep(2)
    typed("edt_url", url)
    typed("edt_user_name", "deneme")
    typed("edt_password", "Deneme123")
    d.screenshot(str(OUT / f"{tag}-dolu.png"))
    if not rid("btn_ok").exists:
        d.press("back")
        time.sleep(1)
    rid("btn_ok").click(timeout=10)
    time.sleep(6)
    d.screenshot(str(OUT / f"{tag}-sonra.png"))
    print(f"{tag} | {url} | {crash() or 'çökme yok'} | önde: {d.app_current().get('package')}", flush=True)


def date_field() -> None:
    fresh()
    rid("btn_create_car").click(timeout=15)
    time.sleep(2)
    typed("edt_name", "Araba")
    rid("menu_save").click(timeout=10)
    time.sleep(3)
    rid("fab_main").click(timeout=15)
    time.sleep(2)
    rid("fab_add_other_expenditure").click(timeout=10)
    time.sleep(3)
    (OUT / "gider.xml").write_text(d.dump_hierarchy(), encoding="utf-8")
    info = rid("edt_date").info
    print("tarih alanı focusable:", info.get("focusable"), "metin:", info.get("text"), flush=True)
    rid("edt_date").click()
    time.sleep(2)
    d.screenshot(str(OUT / "tarih-dokununca.png"))
    d.press("back")
    time.sleep(1)
    sh("input", "text", "12345")
    time.sleep(1)
    print("klavyeden sonra tarih:", rid("edt_date").info.get("text"), flush=True)


def guarded(fn, *args) -> None:
    try:
        fn(*args)
    except Exception as exc:
        d.screenshot(str(OUT / f"hata-{time.time():.0f}.png"))
        print("HATA", fn.__name__, args, type(exc).__name__, str(exc)[:200], flush=True)


for i in range(1, 6):
    guarded(sync, "bulut.example.com/dav", f"adressiz{i}")
for i in range(1, 3):
    guarded(sync, "https://bulut.example.com/dav", f"https{i}")
guarded(date_field)
sys.exit(0)
