"""Android'de dokunmanın süresi: click (bugünkü), down+up olayı, adb input tap. Kısa süre ekranı yarım okutuyor mu?"""
import re, statistics, subprocess, time
import uiautomator2 as u2

d = u2.connect(); print("cihaz", d.info.get("sdkInt"), d.window_size(), flush=True)
def adb(*a): return subprocess.run(["adb", "shell", *a], capture_output=True, text=True).stdout
def el(x, y): d.touch.down(x, y); d.touch.up(x, y)
YOL = {"click": lambda x, y: d.click(x, y), "down+up": el, "adb": lambda x, y: adb("input", "tap", str(x), str(y))}
GERI = {"press": lambda: d.press("back"), "adb": lambda: adb("input", "keyevent", "4")}
def ozet(ad, ts): print(f"{ad:34} ortanca {statistics.median(ts):.3f}  en az {min(ts):.3f}  en çok {max(ts):.3f}  n={len(ts)}", flush=True)
def sure(fn, *a): t = time.monotonic(); fn(*a); return time.monotonic() - t
def metinler(x): return tuple(sorted(set(re.findall(r'text="([^"]+)"', x))))
def ana():
    adb("am", "start", "-S", "-W", "-a", "android.settings.SETTINGS"); time.sleep(1.5)
def satir():
    x = d.dump_hierarchy()
    for m in re.finditer(r'<node[^>]*resource-id="android:id/title"[^>]*bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"', x):
        a, b, c, e = map(int, m.groups())
        if b > 500: return (a + c) // 2, (b + e) // 2
ana(); w, h = d.window_size(); hedef = satir(); print("satır", hedef, flush=True)
# 1) Hiçbir şeyi değiştirmeyen dokunma (başlık alanı)
bos = {k: [] for k in YOL}
for _ in range(15):
    for k, f in YOL.items(): bos[k].append(sure(f, w // 2, 230)); time.sleep(.2)
for k, ts in bos.items(): ozet(f"boş yere dokunma {k}", ts)
# 2) Yeni ekran açan dokunma; araçtaki gibi 0,3 sn sonra okunan ağaç, 1,5 sn sonrakiyle aynı mı?
ana(); ilk = metinler(d.dump_hierarchy())
ac = {k: [] for k in YOL}; ag = {k: [] for k in YOL}; ger = {k: [] for k in GERI}; durum = {k: {"tam": 0, "yarım": 0, "eski ekran": 0} for k in YOL}
ger_durum = {k: {"tam": 0, "eksik": 0} for k in GERI}
for n in range(12):
    for i, (k, f) in enumerate(YOL.items()):
        ac[k].append(sure(f, *hedef)); time.sleep(.3)
        t = time.monotonic(); once = metinler(d.dump_hierarchy()); ag[k].append(time.monotonic() - t); time.sleep(1.5); sonra = metinler(d.dump_hierarchy())
        if sonra == ilk: print("açılmadı", k, flush=True); continue
        durum[k]["eski ekran" if once == ilk else "tam" if once == sonra else "yarım"] += 1
        g = list(GERI)[(n + i) % 2]; ger[g].append(sure(GERI[g])); time.sleep(.3); once = metinler(d.dump_hierarchy()); time.sleep(1)
        ger_durum[g]["tam" if once == metinler(d.dump_hierarchy()) else "eksik"] += 1
for k in YOL: ozet(f"ekran açan dokunma {k}", ac[k]); ozet("   sonraki ağaç", ag[k]); print("   0,3 sn sonra:", durum[k], flush=True)
for k in GERI: ozet(f"geri {k}", ger[k]); print("   0,3 sn sonra:", ger_durum[k], flush=True)
