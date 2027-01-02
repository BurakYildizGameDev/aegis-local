# 1. Kurulum

## Gerekenler

| Bileşen | Not |
|---|---|
| git | `git --version` çalışmalı |
| uv | Python araç yöneticisi; Python'ı da kendisi indirir. Kurulumu aşağıda |
| Java (JDK 17+) | Android SDK araçları için. Android Studio kuruluysa ayrıca gerekmez |
| Android SDK | Emülatör ve `adb`. Kurulumu aşağıda |
| Donanım hızlandırma | Windows: WHPX (Windows Hypervisor Platform), Linux: KVM, macOS: varsayılan |
| Disk | ~10 GB (SDK + imaj + koşu raporları) |

Android'e geçmeden aracı görmek isterseniz yalnız 1. adım yeter: [emülatörsüz demo](demo.md#emülatör-olmadan).

## 1. AegisLocal

Önce uv'yi kurun, sonra **yeni bir terminal açın**:

```powershell
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"   # Windows
```

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh                                      # Linux ve macOS
```

Ardından aracı indirin. Bundan sonraki bütün komutlar bu klasörde çalışır:

```bash
git clone https://github.com/BurakYildizGameDev/aegis-local && cd aegis-local
uv sync --extra android          # ağ trafiği için ayrıca: --extra network
uv run aegis --version
```

## 2. Android SDK ve emülatör

AVD, emülatörde açılan sanal telefondur. Belgelerdeki komutlar `aegis34` adlı AVD'yi kullanır (Android 14).

### Windows

Betik SDK'yı, sistem imajını ve AVD'leri kurar, `ANDROID_HOME` ile `PATH`'i ayarlar; birkaç GB indirir. Kurulu bir SDK
bulursa onu kullanır, yalnız eksikleri ekler:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\setup-android-sdk.ps1
```

Java bulunamazsa betik kurulum komutunu yazar. Bitince **yeni bir terminal açın** ve proje klasörüne dönün.

### Linux ve macOS

[Android Studio](https://developer.android.com/studio)'yu kurup bir kez açın; SDK'yı indirir. Sonra Settings → Android SDK →
SDK Tools sekmesinde "Android SDK Command-line Tools (latest)" kutusunu işaretleyin. Terminalde:

```bash
export ANDROID_HOME="$HOME/Android/Sdk"            # macOS: "$HOME/Library/Android/sdk"
export ANDROID_AVD_HOME="$HOME/.android/avd"       # AVD ve emülatör aynı klasöre baksın
export PATH="$ANDROID_HOME/cmdline-tools/latest/bin:$ANDROID_HOME/platform-tools:$ANDROID_HOME/emulator:$PATH"
mkdir -p "$ANDROID_AVD_HOME"
sdkmanager --install platform-tools emulator "system-images;android-34;google_apis;x86_64"
echo no | avdmanager create avd -n aegis34 -k "system-images;android-34;google_apis;x86_64" -d pixel_6
```

Üç `export` satırını `~/.bashrc` ya da `~/.zshrc` dosyanıza da ekleyin; yoksa yeni terminalde kaybolur. Java yoksa
Studio'nunki kullanılabilir: `export JAVA_HOME=<Android Studio klasörü>/jbr`. Apple Silicon Mac'te `x86_64` yerine
`arm64-v8a` yazın. Linux'ta `/dev/kvm` erişimi gerekir: `sudo usermod -aG kvm "$USER"`, sonra oturumu kapatıp açın.
Masaüstü olmayan Linux'ta emülatör `libpulse.so.0` bulamayabilir: `sudo apt install libpulse0`.

Ayrıntılar ve elle kurulum: [dev-setup-android.md](../dev-setup-android.md).

> Google Play imajı yerine **Google APIs** imajını seçin: AegisLocal bazı kontrollerde `adb root`
> kullanabilir.

## 3. Ortamı denetleyin

```bash
uv run aegis doctor --platform android
```

Her satır bir kontroldür: `ok`, `bilgi`, `UYARI` (çalışır ama dikkat), `HATA` (koşu başlamaz). `HATA` varsa
satırın altındaki öneriyi uygulayın; çıkış kodu 4'tür.

Emülatör kapalıyken `device` satırı `HATA` yazar. Kalan tek hata buysa devam edebilirsiniz: koşu komutlarındaki
`--avd aegis34` emülatörü kendisi başlatır. Elle açmak için ayrı bir terminalde `emulator -avd aegis34 -no-snapshot`.

Sıradaki adım: [5 dakikada demo](demo.md) ya da doğrudan kendi uygulamanızla [ilk koşu](02-ilk-kosu.md).
