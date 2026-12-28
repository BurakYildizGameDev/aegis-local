"""Geçici: AnDraw'ın açtığı seçiciyi dik ve yatay ekranda döker."""
import os, re, subprocess, sys, time
import pytest
from aegis.drivers.android import sample_files
from aegis.drivers.android.device_state import DeviceStateGuard
pytestmark = [pytest.mark.device, pytest.mark.timeout(600)]

def dok(adb, ad):
    time.sleep(3)
    adb.shell("uiautomator", "dump", "/sdcard/d.xml", check=False)
    xml = adb.shell("cat", "/sdcard/d.xml", check=False).stdout
    print(f"\n@@@{ad}@@@{xml}@@@SON@@@", flush=True)
    return xml

def bas(adb, xml, desen):
    m = re.search(r'<node[^>]*' + desen + r'[^>]*bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"', xml)
    print("BAS", desen, bool(m))
    if m:
        a, b, c, d = map(int, m.groups())
        adb.shell("input", "tap", str((a + c) // 2), str((b + d) // 2))

@pytest.mark.parametrize("yon", ["0", "1"])
def test_dokum(adb, tmp_path, yon):
    subprocess.run([sys.executable, "scripts/ci/gercek/indir.py", "andraw", str(tmp_path)], check=True, env={**os.environ, "GERCEK_LISTE": "kor5"})
    [apk] = tmp_path.glob("*.apk")
    paket = apk.name.rsplit("_", 1)[0]
    adb.run("install", "-r", "-g", str(apk), check=False)
    guard = DeviceStateGuard.create(adb, tmp_path / "g.json", "d", adb.serial or "", "x")
    print("push", sample_files.push(adb, guard))
    adb.shell("settings", "put", "system", "accelerometer_rotation", "0")
    adb.shell("settings", "put", "system", "user_rotation", yon)
    adb.shell("monkey", "-p", paket, "-c", "android.intent.category.LAUNCHER", "1", check=False)
    xml = dok(adb, f"y{yon}-app")
    bas(adb, xml, r'text="(?i:pick image)"')
    xml = dok(adb, f"y{yon}-a")
    print("NIYET", [l.strip()[:300] for l in adb.shell("dumpsys", "activity", "activities", check=False).stdout.splitlines() if "act=android.intent" in l and "MAIN" not in l][:4])
    bas(adb, xml, r'content-desc="Show roots"')
    xml = dok(adb, f"y{yon}-b")
    bas(adb, xml, r'text="Downloads"')
    dok(adb, f"y{yon}-c")
    olcu = ("1200", "860", "1200", "320") if yon == "1" else ("540", "1900", "540", "700")
    for n in "de":
        adb.shell("input", "swipe", *olcu, "400")
        dok(adb, f"y{yon}-{n}")
    adb.shell("settings", "put", "system", "user_rotation", "0")
    adb.run("uninstall", paket, check=False)
    guard.restore_all()
