#!/usr/bin/env bash
# Themis ölçümü: kos.sh <uygulama> <aegis|monkey> <tohum> <apk> <paket> <süre sn>
# Çökmeler iki araçta da aynı yerden, telefonun günlüğünden sayılır. Kayıt: kosu/<uygulama>-<araç>-<tohum>
set -uo pipefail
uygulama="$1"
arac="$2"
tohum="$3"
apk="$4"
paket="$5"
sure="$6"
k="kosu/$uygulama-$arac-$tohum"
mkdir -p "$k"

adb logcat -b all -c || true
adb shell date +%s | tr -d '\r' > "$k/basladi"
(while true; do adb logcat -b main,system,crash -v epoch >> "$k/logcat.txt" 2>/dev/null; sleep 1; done) &
gunluk=$!

if [ "$arac" = monkey ]; then
  # Seçenekler Themis'in run_monkey.sh dosyasından; tohum eklendi. Monkey erken biterse kalan süre için yeniden açılır.
  son=$((SECONDS + sure))
  tur=0
  while [ $((son - SECONDS)) -gt 5 ]; do
    timeout $((son - SECONDS)) adb shell monkey -p "$paket" -s $((tohum + 1000 * tur)) -v --throttle 200 \
      --ignore-crashes --ignore-timeouts --ignore-security-exceptions 1000000 >> "$k/monkey.txt" 2>&1
    echo "monkey turu $tur çıkış $?" >> "$k/turlar.txt"
    tur=$((tur + 1))
    sleep 2
  done
  adb shell pkill -f com.android.commands.monkey || true
else
  uv run aegis run -p android -a "$apk" -c scripts/ci/gercek/cevrimdisi.yaml -d "$sure" --mode standard \
    --seed "$tohum" --fail-on none --format html --out "$k"
  echo $? > "$k/cikis_kodu"
fi
sleep 3
adb shell date +%s | tr -d '\r' > "$k/bitti"
pgrep -f qemu-system > /dev/null || echo "emülatör kapandı" > "$k/emulator_kapandi"
kill "$gunluk"
pkill -f "adb logcat -b main,system,crash" || true
gzip -f "$k/logcat.txt"
