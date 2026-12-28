"""Geçici: ses seçicisinin ekranlarını döker."""
import re, time
import pytest
from aegis.drivers.android import sample_files
from aegis.drivers.android.device_state import DeviceStateGuard
pytestmark = pytest.mark.device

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

def test_dokum(adb, tmp_path):
    guard = DeviceStateGuard.create(adb, tmp_path / "g.json", "d", adb.serial or "", "x")
    print("push", sample_files.push(adb, guard))
    print(adb.shell("content", "query", "--uri", "content://media/external/file", "--projection", "_display_name:mime_type:date_modified", check=False).stdout)
    for ad, tur in (("ses", "audio/*"), ("video", "video/*"), ("hepsi", "*/*")):
        adb.shell("am", "start", "-W", "-a", "android.intent.action.OPEN_DOCUMENT", "-c", "android.intent.category.OPENABLE", "-t", tur, check=False)
        xml = dok(adb, ad + "-1")
        if ad != "hepsi":
            bas(adb, xml, r'content-desc="Show roots"')
            xml = dok(adb, ad + "-2")
            bas(adb, xml, r'text="Downloads"')
            dok(adb, ad + "-3")
        adb.shell("am", "force-stop", "com.google.android.documentsui", check=False)
        adb.shell("am", "force-stop", "com.android.documentsui", check=False)
    guard.restore_all()
