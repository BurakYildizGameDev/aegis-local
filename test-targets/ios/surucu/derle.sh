#!/usr/bin/env bash
# Simülatör uygulamasının hatalı ve düzgün sürümünü derler (macOS + Xcode). Kullanım: derle.sh <çıktı klasörü>
set -euo pipefail
kaynak="$(cd "$(dirname "$0")" && pwd)"
sdk="$(xcrun --sdk iphonesimulator --show-sdk-path)"
for ad in hatali duzgun; do
  app="$1/$ad/AegisNotlar.app"
  mkdir -p "$app"
  bayrak=(-O0)
  [[ $ad == hatali ]] && bayrak+=(-DHATALI)
  xcrun --sdk iphonesimulator clang -target "$(uname -m)-apple-ios15.0-simulator" -isysroot "$sdk" -fobjc-arc \
    -fstack-protector-all "${bayrak[@]}" -framework UIKit -framework Foundation "$kaynak/main.m" -o "$app/AegisNotlar"
  cp "$kaynak/Info.plist" "$app/Info.plist"
  codesign -s - "$app"
done
