#!/usr/bin/env bash
# GitHub Actions'ta (Linux + KVM) aegis<API> emülatörünü kurar ve açar; API verilmezse 34. Yerelde: docs/dev-setup-android.md
set -euo pipefail
API="${1:-34}"
AVD="aegis${API}"
IMAGE="system-images;android-${API};google_apis;x86_64"
TOOLS="$ANDROID_HOME/cmdline-tools/latest/bin"
# avdmanager XDG dizinini, emulator ~/.android'i seçebiliyor; ikisi de aynı yere baksın.
export ANDROID_AVD_HOME="$HOME/.android/avd"
mkdir -p "$ANDROID_AVD_HOME"

# KVM aygıtı varsayılan olarak yalnızca root'a açıktır.
echo 'KERNEL=="kvm", GROUP="kvm", MODE="0666", OPTIONS+="static_node=kvm"' | sudo tee /etc/udev/rules.d/99-kvm4all.rules
sudo udevadm control --reload-rules
sudo udevadm trigger --name-match=kvm

yes 2>/dev/null | "$TOOLS/sdkmanager" --licenses >/dev/null || true
# İndirme arada bir yarıda kesiliyor ("Premature EOF"); koşu hiç başlamadan iş düşüyordu.
for attempt in 1 2 3; do
  "$TOOLS/sdkmanager" --install platform-tools emulator "$IMAGE" >/dev/null && break
  [ "$attempt" -lt 3 ] || { echo "SDK paketleri indirilemedi" >&2; exit 1; }
  sleep 15
done
echo no | "$TOOLS/avdmanager" create avd --force --name "$AVD" --package "$IMAGE" --device pixel_6
cat >> "$ANDROID_AVD_HOME/$AVD.avd/config.ini" <<INI
hw.ramSize=4096
hw.cpu.ncore=4
hw.keyboard=yes
disk.dataPartition.size=6G
INI

ADB="$ANDROID_HOME/platform-tools/adb"
"$ADB" start-server
cat > "$RUNNER_TEMP/emu.sh" <<SH
ulimit -c 0
"$ANDROID_HOME/emulator/emulator" -avd "$AVD" -no-window -no-audio -no-boot-anim -no-snapshot -verbose -gpu swiftshader_indirect -feature -Vulkan
echo "EMULATOR CIKIS \$? \$(date -u +%T)"
SH
nohup bash "$RUNNER_TEMP/emu.sh" > "$RUNNER_TEMP/emulator.log" 2>&1 &
for _ in $(seq 150); do
  if [ "$("$ADB" shell getprop sys.boot_completed 2>/dev/null | tr -d '\r')" = 1 ]; then
    # Açılışın artçı işleri (ilk turda yük 12-17 ölçüldü) sürerken koşu başlamasın; en çok 4 dk.
    for _ in $(seq 48); do
      sleep 5
      load=$("$ADB" shell cat /proc/loadavg | cut -d. -f1)
      [ "$load" -lt 3 ] && break
    done
    "$ADB" shell uptime
    exit 0
  fi
  sleep 2
done
tail -50 "$RUNNER_TEMP/emulator.log"
echo "emülatör 5 dakikada açılmadı" >&2
exit 1
