#!/usr/bin/env bash
# AegisTarget'ın istediği NDK'yı kurar. İndirme bazen yarıda kalır ve bütün turu düşürür; birkaç kez denenir.
set -uo pipefail
gradle=test-targets/android/AegisTarget/app/build.gradle.kts
surum="$(sed -n 's/.*ndkVersion = "\([0-9.]*\)".*/\1/p' "$gradle")"
if [ -z "$surum" ]; then
  echo "ndkVersion okunamadı: $gradle" >&2
  exit 1
fi
arac="$ANDROID_HOME/cmdline-tools/latest/bin/sdkmanager"
yes | "$arac" --licenses > /dev/null
for deneme in 1 2 3 4; do
  if "$arac" --install "ndk;$surum" > /dev/null && [ -f "$ANDROID_HOME/ndk/$surum/source.properties" ]; then
    echo "NDK $surum hazır ($deneme. deneme)"
    exit 0
  fi
  echo "::warning::NDK $surum kurulamadı ($deneme. deneme)"
  sleep $((deneme * 15))
done
exit 1
