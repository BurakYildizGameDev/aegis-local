# Android geliştirme ortamı kurulumu

AegisLocal'ın Android sürücüsü ve AegisTarget için gereken araçlar. Tasarım dayanağı:
TDD-2 §3 (ortam gereksinimleri), §3.2 (AVD önerisi).

## Özet

| Bileşen | Sürüm / paket | Not |
|---|---|---|
| Python | 3.12+ | `uv` gerekirse kendisi indirir |
| JDK | 17+ (`JAVA_HOME`) | sdkmanager, avdmanager ve Gradle için. `PATH`'teki `java` farklı olabilir; Gradle `JAVA_HOME`'u kullanır |
| SDK cmdline-tools | `cmdline-tools;latest` | sdkmanager, avdmanager |
| platform-tools | güncel | `adb` (preflight: sürüm ≥ 34) |
| emulator | güncel | |
| platforms | `platforms;android-36` | AegisTarget `compileSdk 36` |
| build-tools | `build-tools;36.1.0` | aapt2, apksigner (statik analiz yedeği) |
| Sistem imajları | `system-images;android-{34,30,36};google_apis;x86_64` | Apple Silicon'da `arm64-v8a` |

## Standart AVD'ler

| Ad | İmaj | Rol |
|---|---|---|
| `aegis34` | `system-images;android-34;google_apis;x86_64` | **Birincil** test imajı; `adb root` mümkün (Google APIs, Play değil) |
| `aegis30` | `system-images;android-30;google_apis;x86_64` | En düşük desteklenen API (`ApplicationExitInfo` mevcut) |
| `aegis36` | `system-images;android-36;google_apis;x86_64` | Opsiyonel. Google Play 31 Ağustos 2026'dan beri targetSdk 36 istiyor; güncel uygulama davranışı |

Ortak ayarlar (`~/.android/avd/<ad>.avd/config.ini`): `hw.ramSize=4096`,
`disk.dataPartition.size=6G`, `hw.keyboard=yes`, cihaz profili `pixel_6`, dil İngilizce
(varsayılan). Sistem diyalogları en güvenilir İngilizce'de tanınır (TDD-2 §6.10).

## Windows

### 1. Donanım hızlandırma

WHPX önerilir; Hyper-V ile birlikte çalışır. Etkin değilse **yönetici** PowerShell'de:

```powershell
Enable-WindowsOptionalFeature -Online -FeatureName HypervisorPlatform -All
# yeniden başlatın
```

AEHD (Android Emulator Hypervisor Driver) alternatiftir ama yalnızca Hyper-V **kapalıyken**
çalışır. Kontrol: `emulator -accel-check`.

### 2. Otomatik kurulum (önerilen)

```powershell
powershell -ExecutionPolicy Bypass -File scripts\setup-android-sdk.ps1            # aegis34 + aegis30
powershell -ExecutionPolicy Bypass -File scripts\setup-android-sdk.ps1 -WithApi36 # + aegis36
```

Betik: cmdline-tools'u indirip sha1'ini Google'ın depo dizininden doğrular, SDK lisanslarını
**sizin onayınıza** sunar, paketleri kurar, var olmayan AVD'leri oluşturur (var olanlara
dokunmaz), `ANDROID_HOME` ve `PATH`'i kullanıcı ortamına ekler (`-NoEnv` ile atlanır) ve
`emulator -accel-check` çalıştırır. SDK yeri: `ANDROID_HOME` → `ANDROID_SDK_ROOT` →
`%LOCALAPPDATA%\Android\Sdk` (`-SdkRoot` ile değiştirilebilir).

### 3. Elle kurulum

1. <https://developer.android.com/studio#command-tools> adresinden Windows cmdline-tools
   arşivini indirin; içindeki `cmdline-tools` klasörünü `%LOCALAPPDATA%\Android\Sdk\cmdline-tools\latest`
   olarak yerleştirin.
2. Paketler ve AVD:

```powershell
$env:ANDROID_HOME = "$env:LOCALAPPDATA\Android\Sdk"
$bin = "$env:ANDROID_HOME\cmdline-tools\latest\bin"
& "$bin\sdkmanager.bat" --licenses
& "$bin\sdkmanager.bat" "platform-tools" "emulator" "platforms;android-36" "build-tools;36.1.0" `
    "system-images;android-34;google_apis;x86_64" "system-images;android-30;google_apis;x86_64"
'no' | & "$bin\avdmanager.bat" create avd -n aegis34 -k "system-images;android-34;google_apis;x86_64" -d pixel_6
'no' | & "$bin\avdmanager.bat" create avd -n aegis30 -k "system-images;android-30;google_apis;x86_64" -d pixel_6
```

3. `%ANDROID_HOME%\platform-tools`, `%ANDROID_HOME%\emulator` ve
   `%ANDROID_HOME%\cmdline-tools\latest\bin` dizinlerini `PATH`'e ekleyin.

## Linux (CI ve önerilen sunucu ortamı)

```bash
# KVM: /dev/kvm erişimi gerekir
ls -l /dev/kvm && groups | grep -q kvm || sudo usermod -aG kvm "$USER"

export ANDROID_HOME="$HOME/Android/Sdk"
sdkmanager --licenses
sdkmanager "platform-tools" "emulator" "platforms;android-36" "build-tools;36.1.0" \
  "system-images;android-34;google_apis;x86_64" "system-images;android-30;google_apis;x86_64"
echo no | avdmanager create avd -n aegis34 -k "system-images;android-34;google_apis;x86_64" -d pixel_6
echo no | avdmanager create avd -n aegis30 -k "system-images;android-30;google_apis;x86_64" -d pixel_6
emulator -accel-check
```

## macOS

Hypervisor.framework yerleşiktir. Apple Silicon'da imajlar `arm64-v8a`'dır
(`system-images;android-34;google_apis;arm64-v8a`); komutlar Linux ile aynıdır.

## Doğrulama (A-Faz 0 kabul kriterleri)

```bash
emulator -avd aegis34 -netdelay none -netspeed full -no-boot-anim   # ayrı terminalde
adb devices                                  # emulator-5554  device
adb shell getprop ro.build.version.sdk       # 34
adb shell getprop sys.boot_completed         # 1

cd test-targets/android/AegisTarget
./gradlew installDebug                       # Windows: .\gradlew.bat installDebug
adb shell pm path com.aegis.target           # package:/data/app/...
```

Headless (CI): `emulator -avd aegis34 -no-window -no-audio -no-boot-anim -gpu swiftshader_indirect -read-only`.

## Sık sorunlar

| Belirti | Çözüm |
|---|---|
| `emulator: ERROR: x86_64 emulation currently requires hardware acceleration!` | WHPX'i etkinleştirin (yukarıda) veya BIOS'ta sanallaştırmayı (VT-x/AMD-V) açın |
| `adb: command not found` | Yeni terminal açın (PATH) veya `%ANDROID_HOME%\platform-tools` ekleyin |
| `SDK location not found` (Gradle) | `ANDROID_HOME` tanımlayın veya AegisTarget içinde `local.properties` → `sdk.dir=...` (depoya girmez) |
| Gradle "Unsupported class file major version" | `JAVA_HOME` JDK 17+ olmalı |
| Emülatör çok yavaş | Hızlandırma kapalı; `emulator -accel-check` çıktısına bakın |
