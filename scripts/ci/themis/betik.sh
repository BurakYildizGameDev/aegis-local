#!/usr/bin/env bash
# Themis'in kendi betiğiyle hatayı yeniden üretir: betik.sh <uygulama> <hata> <paket>. En çok 3 deneme.
set -uo pipefail
uygulama="$1"
hata="$2"
paket="$3"
k="kosu/$uygulama-betik-$hata"
mkdir -p "$k"
uv run python - "$uygulama" "$hata" "$RUNNER_TEMP/betik.py" <<'PY' || exit 1
import hashlib, sys, urllib.request, yaml
liste = yaml.safe_load(open("scripts/ci/gercek/themis.yaml", encoding="utf-8"))["uygulamalar"]
kayit = liste[sys.argv[1]]["hatalar"][sys.argv[2]]
veri = urllib.request.urlopen(kayit["betik"], timeout=60).read()
if hashlib.sha256(veri).hexdigest() != kayit["betik_sha256"]:
    raise SystemExit("betiğin SHA-256'sı tutmuyor")
open(sys.argv[3], "wb").write(veri)
PY
adb logcat -b all -c || true
adb shell date +%s | tr -d '\r' > "$k/basladi"
for n in 1 2 3; do
  adb shell am force-stop "$paket"
  timeout 150 uv run --no-project --with "uiautomator2==2.16.26" --with "setuptools<81" \
    python "$RUNNER_TEMP/betik.py" emulator-5554 >> "$k/betik.txt" 2>&1
  echo "deneme $n çıkış $?" >> "$k/betik.txt"
  adb exec-out screencap -p > "$k/ekran-$n.png" || true
done
adb logcat -d -b main,system,crash -v epoch > "$k/logcat.txt"
adb shell date +%s | tr -d '\r' > "$k/bitti"
gzip -f "$k/logcat.txt"
