#!/usr/bin/env bash
# Emülatörün ağını kapatır; açık kalırsa hata verir.
set -eo pipefail
adb shell cmd connectivity airplane-mode enable
adb shell svc wifi disable || true
adb shell svc data disable || true
sleep 5
if adb shell ping -c 1 -W 3 1.1.1.1 >/dev/null 2>&1; then
  echo "uçak modunda ağ hâlâ açık (ping)" >&2
  exit 1
fi
adb shell dumpsys connectivity | grep -i "active default network" || true
if ! adb shell dumpsys connectivity | grep -qi "active default network: none"; then
  echo "uçak modunda varsayılan ağ hâlâ var" >&2
  exit 1
fi
echo "ağ kapalı"
