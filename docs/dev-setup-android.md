# Android geliştirme ortamı kurulumu

AegisLocal'ın Android sürücüsü ve AegisTarget için gereken araçlar. Tasarım dayanağı:
TDD-2 §3 (ortam gereksinimleri), §3.2 (AVD önerisi).

## Özet

| Bileşen | Sürüm / paket | Not |
|---|---|---|
| Python | 3.12+ | `uv` gerekirse kendisi indirir |
| JDK | 17+ (`JAVA_HOME`) | sdkmanager, avdmanager ve Gradle için. `PATH`'teki `java` farklı olabilir; Gradle `JAVA_HOME`'u kullanır |
| SDK cmdline-tools | `cmdline-tools;latest` | avdmanager; paket yönetimi yeni sürümlerde `android sdk` (Android CLI), eskilerde sdkmanager — aşağıdaki nota bakın |
| platform-tools | güncel | `adb` (preflight: sürüm ≥ 34) |
| emulator | güncel | |
| platforms | `platforms;android-37.2` | AegisTarget `compileSdk 37.2` (Compose BOM 2026.12 kütüphaneleri 37.1+ istiyor) |
| build-tools | 36.x+ (yoksa `build-tools;36.1.0`) | aapt2, apksigner (statik analiz yedeği) |
| Sistem imajları | `system-images;android-{34,30,36};google_apis;x86_64` | Apple Silicon'da `arm64-v8a` |

> **sdkmanager kullanımdan kalktı (cmdline-tools 17093898+, 2026-12 itibarıyla doğrulandı).**
> Yeni cmdline-tools paketi `android.exe` (Android CLI) içerir; `sdkmanager` çağrıları `android sdk`'ye yönlendirilir.
> Kurulum sırasında karşılaşılan farklar:
>
> | Konu | Klasik sdkmanager | Android CLI |
> |---|---|---|
> | Paket yolu | `system-images;android-34;google_apis;x86_64` | `system-images/android-34/google_apis/x86_64` |
> | Kurulum | `sdkmanager "<paket>"` | `android --no-metrics --sdk=<SDK> sdk install <paket>...` |
> | Lisans | `sdkmanager --licenses` | ayrı adım yok |
> | Kullanım metrikleri | — | **varsayılan açık**; her çağrıda `--no-metrics` verin |
>
> Windows'ta yönlendiren `sdkmanager.bat`, `;` içeren paket adlarını `cmd` ayırıcısı olarak böler ("Package platforms not found")
> ve yine de 0 çıkış koduyla döner. Bu yüzden kurulum betiği yeni CLI varsa `android.exe`'yi doğrudan çağırır ve her paketin
> diskte olduğunu ayrıca doğrular. `avdmanager` kullanımdan kalkmadı; `android emulator create` yalnızca hazır profil alır
> (AVD adı/imaj seçilemez), bu yüzden standart AVD'ler `avdmanager` ile oluşturulur.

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

Betik önce **mevcut bir SDK arar**: `ANDROID_HOME` → `ANDROID_SDK_ROOT` → `C:\android-sdk` →
`%USERPROFILE%\Android\Sdk` → `%LOCALAPPDATA%\Android\Sdk` (`-SdkRoot` ile zorlanabilir). Hiçbiri yoksa
cmdline-tools'u indirir ve sha1'ini Google'ın depo dizininden doğrular. Ardından yalnızca **eksik**
paketleri kurar ve diskte olduklarını doğrular, var olmayan AVD'leri oluşturur (var olanlara dokunmaz),
`ANDROID_HOME` ve `PATH`'i kullanıcı ortamına ekler (`-NoEnv` ile atlanır) ve `emulator -accel-check`
çalıştırır. Klasik sdkmanager kullanılıyorsa lisanslar size sorulur; `-AcceptLicenses` etkileşimsiz onaylar.

### 3. Elle kurulum

1. <https://developer.android.com/studio#command-tools> adresinden Windows cmdline-tools
   arşivini indirin; içindeki `cmdline-tools` klasörünü `%LOCALAPPDATA%\Android\Sdk\cmdline-tools\latest`
   olarak yerleştirin.
2. Paketler ve AVD:

```powershell
$env:ANDROID_HOME = "$env:LOCALAPPDATA\Android\Sdk"
$bin = "$env:ANDROID_HOME\cmdline-tools\latest\bin"
# yeni cmdline-tools (android.exe var) — paket yolları "/" ile, metrikler kapalı:
& "$bin\android.exe" --no-metrics "--sdk=$env:ANDROID_HOME" sdk install platform-tools emulator `
    platforms/android-37.2 build-tools/36.1.0 `
    system-images/android-34/google_apis/x86_64 system-images/android-30/google_apis/x86_64
# eski cmdline-tools (yalnızca sdkmanager.bat) — paket yolları ";" ile:
#   & "$bin\sdkmanager.bat" --licenses
#   & "$bin\sdkmanager.bat" "platform-tools" "emulator" "platforms;android-37.2" "build-tools;36.1.0" `
#       "system-images;android-34;google_apis;x86_64" "system-images;android-30;google_apis;x86_64"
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
android --no-metrics sdk install platform-tools emulator platforms/android-37.2 build-tools/36.1.0 \
  system-images/android-34/google_apis/x86_64 system-images/android-30/google_apis/x86_64
# eski cmdline-tools: sdkmanager --licenses; sdkmanager "platforms;android-37.2" ... (";" biçimi)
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

Headless (CI): `emulator -avd aegis34 -no-window -no-audio -no-boot-anim -gpu swangle_indirect -read-only`. `swiftshader_indirect`
bazı uygulamalarda emülatörü çökertir (ADR 0078).

## Sık sorunlar

| Belirti | Çözüm |
|---|---|
| `emulator: ERROR: x86_64 emulation currently requires hardware acceleration!` | WHPX'i etkinleştirin (yukarıda) veya BIOS'ta sanallaştırmayı (VT-x/AMD-V) açın |
| `adb: command not found` | Yeni terminal açın (PATH) veya `%ANDROID_HOME%\platform-tools` ekleyin |
| `SDK location not found` (Gradle) | `ANDROID_HOME` tanımlayın veya AegisTarget içinde `local.properties` → `sdk.dir=...` (depoya girmez) |
| Gradle "Unsupported class file major version" | `JAVA_HOME` JDK 17+ olmalı |
| Emülatör çok yavaş | Hızlandırma kapalı; `emulator -accel-check` çıktısına bakın |
