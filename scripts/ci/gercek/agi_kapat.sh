#!/usr/bin/env bash
# Emülatörün ağını kapatır; 30 saniye içinde kapanmazsa hata verir.
set -eo pipefail
adb shell cmd connectivity airplane-mode enable
adb shell svc wifi disable || true
adb shell svc data disable || true

kapali() {
  if adb shell ping -c 1 -W 3 1.1.1.1 > /dev/null 2>&1; then
    neden="ağ hâlâ açık (ping)"
    return 1
  fi
  # Çıktı değişkene alınır: `grep -q` erken kapanınca adb'nin yarım kalması pipefail ile hata sayılırdı.
  baglanti="$(adb shell dumpsys connectivity)" || { neden="dumpsys okunamadı"; return 1; }
  if ! grep -qi "active default network: none" <<< "$baglanti"; then
    neden="varsayılan ağ hâlâ var"
    return 1
  fi
}

for _ in 1 2 3 4 5 6; do
  sleep 5
  if kapali; then
    echo "ağ kapalı"
    exit 0
  fi
done
echo "uçak modunda $neden" >&2
exit 1
