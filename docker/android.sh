#!/usr/bin/env bash
# İmaj derlenirken: SDK paketleri ve standart AVD (docs/dev-setup-android.md, "Standart AVD'ler").
set -euo pipefail
API="$1"
TOOLS="$ANDROID_HOME/cmdline-tools/latest/bin"
IMAGE="system-images;android-${API};google_apis;x86_64"
yes 2>/dev/null | "$TOOLS/sdkmanager" --licenses >/dev/null || true
# İndirme arada bir yarıda kesiliyor ("Premature EOF").
for attempt in 1 2 3; do
  "$TOOLS/sdkmanager" --install platform-tools emulator "$IMAGE" >/dev/null && break
  [ "$attempt" -lt 3 ] || exit 1
  sleep 15
done
echo no | "$TOOLS/avdmanager" create avd --force --name "aegis${API}" --package "$IMAGE" --device pixel_6
cat >> "$ANDROID_AVD_HOME/aegis${API}.avd/config.ini" <<INI
hw.ramSize=4096
hw.cpu.ncore=4
hw.keyboard=yes
disk.dataPartition.size=6G
INI
