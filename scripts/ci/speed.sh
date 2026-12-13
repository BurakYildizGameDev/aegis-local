#!/usr/bin/env bash
# Emülatörün hızı (ms; küçük iyi). Koşular arası fark koddan mı, ortamdan mı geliyor: aynı ölçüm iki uçta da alınır.
adb shell 'ms() { s=$(date +%s%N); "$@" >/dev/null 2>&1; e=$(date +%s%N); echo $(((e - s) / 1000000)); }
spin() { i=0; while [ $i -lt 100000 ]; do i=$((i + 1)); done; }
forks() { i=0; while [ $i -lt 50 ]; do /system/bin/true; i=$((i + 1)); done; }
calls() { i=0; while [ $i -lt 40 ]; do service check activity; i=$((i + 1)); done; }
echo "hız: hesap=$(ms spin) süreç=$(ms forks) servis=$(ms calls)"; uptime'
