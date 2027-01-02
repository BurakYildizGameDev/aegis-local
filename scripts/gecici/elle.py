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
    sh("pm", "grant", PKG, "android.permission.POST_NOTIFICATIONS")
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


def ime() -> str:
    return sh("dumpsys", "input_method")


def probe() -> None:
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
    (OUT / "once.txt").write_text(ime(), encoding="utf-8")
    for name in ("edt_title", "edt_mileage", "edt_price", "edt_note"):
        el = rid(name)
        if not el.exists:
            d.swipe(500, 1500, 500, 700, 0.3)
            time.sleep(1)
        if not el.exists:
            print(name, "yok", flush=True)
            continue
        el.set_text("Ab1,2-c3.4x")
        print(name, "| set_text:", repr(el.get_text()), flush=True)
        el.click()
        for wait in (0.0, 0.3, 1.0):
            time.sleep(wait)
            t = time.perf_counter()
            dump = ime()
            dt = time.perf_counter() - t
            lines = [x.strip()[:200] for x in dump.splitlines() if "inputType" in x]
            print(f"  bekle {wait} dumpsys {dt * 1000:.0f} ms", lines, flush=True)
        (OUT / f"{name}.txt").write_text(dump, encoding="utf-8")
        for text in ("Ab1,2-c3.4x", "-12.5", "99999999999999999999"):
            t = time.perf_counter()
            d.clear_text()
            d.send_keys(text, clear=False)
            dt = time.perf_counter() - t
            time.sleep(0.3)
            print(f"  send_keys {text!r} -> {el.get_text()!r} {dt * 1000:.0f} ms", flush=True)
        dump = ime()
        print("  u2 IME sonrasi", [x.strip()[:200] for x in dump.splitlines() if "inputType" in x], flush=True)
        if "mInputShown=true" in dump:
            d.press("back")
            time.sleep(1)


try:
    probe()
except Exception as exc:
    d.screenshot(str(OUT / "hata.png"))
    print("HATA", type(exc).__name__, str(exc)[:300], flush=True)
sys.exit(0)
