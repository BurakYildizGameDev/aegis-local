#!/usr/bin/env bash
# İki araca da aynı başlangıç: izinler verilir, telefona aynı dosyalar konur (Themis de böyle yapar).
# hazirla.sh <apk> <paket>
set -euo pipefail
apk="$1"
paket="$2"
adb logcat -G 16M || true
adb install -r -g -t "$apk"  # -t: MyExpenses "yalnız test" işaretli
# Android 11'in "bütün dosyalara erişim" izni; istemeyen uygulamada komut etkisizdir.
adb shell appops set "$paket" MANAGE_EXTERNAL_STORAGE allow || true

d="$RUNNER_TEMP/belgeler"
mkdir -p "$d"
echo "ornek metin" > "$d/data.txt"
head -c 3000000 /dev/urandom > "$d/icerik.bin"
tar -czf "$d/gz.tar.gz" -C "$d" data.txt icerik.bin
head -c 60000000 /dev/urandom > "$d/buyuk.bin"
(cd "$d" && zip -q -0 android-studio-2020.3.1.22-windows.zip buyuk.bin data.txt)
rm "$d/buyuk.bin" "$d/icerik.bin"
adb push "$d/." /sdcard/Download/
adb shell ls -l /sdcard/Download
