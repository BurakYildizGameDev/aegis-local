#!/usr/bin/env bash
# Hatalı ve düzgün IPA'yı, bir de simülatör .app'ini derler (macOS + Xcode). Kullanım: derle.sh <çıktı klasörü>
set -euo pipefail
kaynak="$(cd "$(dirname "$0")" && pwd)"
mkdir -p "$1"
cikti="$(cd "$1" && pwd)"

derle() { # ad sdk hedef bayraklar...
  local ad="$1" sdk="$2" hedef="$3"
  shift 3
  local app="$cikti/$ad/Payload/Ornek.app"
  mkdir -p "$app"
  xcrun --sdk "$sdk" clang -target "$hedef" -isysroot "$(xcrun --sdk "$sdk" --show-sdk-path)" -O0 \
    -framework UIKit -framework Foundation -framework Contacts "$@" "$kaynak/main.m" -o "$app/Ornek"
  plutil -convert binary1 -o "$app/Info.plist" "$kaynak/$([[ $ad == hatali ]] && echo hatali || echo duzgun).plist"
}

derle hatali iphoneos arm64-apple-ios15.0 -DHATALI -fno-objc-arc -fno-stack-protector
codesign -s - --entitlements "$kaynak/hatali.entitlements" --generate-entitlement-der "$cikti/hatali/Payload/Ornek.app"
derle duzgun iphoneos arm64-apple-ios15.0 -fobjc-arc -fstack-protector-all
cp "$kaynak/duzgun.xcprivacy" "$cikti/duzgun/Payload/Ornek.app/PrivacyInfo.xcprivacy"
codesign -s - --entitlements "$kaynak/duzgun.entitlements" --generate-entitlement-der "$cikti/duzgun/Payload/Ornek.app"
derle simulator iphonesimulator arm64-apple-ios15.0-simulator -fobjc-arc -fstack-protector-all
codesign -s - "$cikti/simulator/Payload/Ornek.app"
for ad in hatali duzgun; do (cd "$cikti/$ad" && zip -qry "../$ad.ipa" Payload); done
