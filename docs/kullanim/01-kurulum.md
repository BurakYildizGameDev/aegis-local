# 1. Kurulum

## Gerekenler

| Bileşen | Not |
|---|---|
| Python 3.12+ | [uv](https://docs.astral.sh/uv/) önerilir; Python'ı kendisi indirir |
| Android SDK | `platform-tools` (adb), `emulator`, bir sistem imajı (`android-34` önerilir) |
| Donanım hızlandırma | Windows: WHPX (Windows Hypervisor Platform), Linux: KVM, macOS: varsayılan |
| Disk | ~10 GB (SDK + imaj + koşu raporları) |

JDK yalnızca örnek hedef uygulamayı (AegisTarget) kendiniz derlemek isterseniz gerekir.

## 1. AegisLocal

```bash
git clone https://github.com/BurakYildizGameDev/aegis-local && cd aegis-local
uv sync --extra android          # ağ trafiği için ayrıca: --extra network
uv run aegis --version
```

## 2. Android SDK ve emülatör

SDK'yı kurmanın en kısa yolu Android Studio'dur. Studio kullanmıyorsanız Windows'ta
`scripts/setup-android-sdk.ps1` gerekli paketleri kurar; ayrıntılar
[dev-setup-android.md](../dev-setup-android.md)'de.

`ANDROID_HOME` ortam değişkeni SDK dizinini göstermelidir (ör. `C:\android-sdk`). Ardından bir AVD
oluşturun:

```bash
avdmanager create avd -n aegis34 -k "system-images;android-34;google_apis;x86_64" -d pixel_6
```

> Google Play imajı yerine **Google APIs** imajını seçin: AegisLocal bazı kontrollerde `adb root`
> kullanabilir.

## 3. Ortamı denetleyin

```bash
uv run aegis doctor --platform android
```

Her satır bir kontroldür: `ok`, `bilgi`, `UYARI` (çalışır ama dikkat), `HATA` (koşu başlamaz). `HATA` varsa
satırın altındaki öneriyi uygulayın; çıkış kodu 4'tür. Emülatör açık değilse önce başlatın:

```bash
emulator -avd aegis34 -no-snapshot        # ya da: aegis run ... --avd aegis34 (kendisi başlatır)
```

Sıradaki adım: [5 dakikada demo](demo.md) ya da doğrudan kendi uygulamanızla [ilk koşu](02-ilk-kosu.md).
