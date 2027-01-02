# 5 dakikada demo

AegisTarget, hataları bilerek eklenmiş küçük bir not uygulamasıdır. Kendi uygulamanıza geçmeden önce aracı onunla deneyin.

[Kurulum](01-kurulum.md) bitmiş ve `aegis34` AVD'si oluşturulmuş olmalı. Emülatörsüz denemek için en alttaki yola bakın.

## 1. Uygulamayı alın

Derlenmiş APK, sürüm sayfasındaki `aegis-target-debug.apk` dosyasıdır:
<https://github.com/BurakYildizGameDev/aegis-local/releases/latest>. "Assets" bölümünden indirip `aegis-local` klasörüne
taşıyın; aşağıdaki komutlar o klasörde çalışır.

## 2. Koşun

macOS ve Linux:

```bash
export AEGIS_TARGET_EMAIL=demo@aegis.test AEGIS_TARGET_PASSWORD=Aegis-2026
uv run aegis run --platform android --artifact aegis-target-debug.apk --avd aegis34 --duration 180 \
  --config test-targets/android/AegisTarget/aegis_setup_flows.yaml
```

Windows (PowerShell):

```powershell
$env:AEGIS_TARGET_EMAIL = "demo@aegis.test"; $env:AEGIS_TARGET_PASSWORD = "Aegis-2026"
uv run aegis run --platform android --artifact aegis-target-debug.apk --avd aegis34 --duration 180 `
  --config test-targets/android/AegisTarget/aegis_setup_flows.yaml
```

Bu hesap yalnızca bu uygulamada vardır. Emülatörde uygulamanın kurulduğunu, giriş yapıldığını ve ekranların gezildiğini
görürsünüz.

## 3. Rapora bakın

Son satırda yazan klasördeki `report.html` dosyasını tarayıcıda açın. Bu bulgular her koşuda çıkar:

| Bulgu | Uygulamadaki hata |
|---|---|
| `PRIV-LOG-001` | Giriş denemesi parolayı sistem loguna yazıyor |
| `PRIV-STORE-001` | Parola taslağı SharedPreferences'ta düz metin |
| `STATIC-SECRET-AWS` | Kaynaklarda gömülü (sahte) AWS anahtarı |
| `STATIC-AND-007` | İki ContentProvider izinsiz dışa açık |

Çökme, ANR ve bellek sızıntısı gibi hatalar keşfin yoluna bağlıdır; 3 dakikada bir kısmı çıkar. Hepsini görmek için süreyi
900 yapın. Tam liste: [AegisTarget](../../test-targets/android/AegisTarget/README.md).

Çıkış kodu 1 olur. Bu hata değildir: yüksek şiddetli bulgu var demektir ([çıkış kodları](09-ci.md)).

## 4. Bir bulguyu tekrar üretin

Raporda bir çökme kartındaki komutu çalıştırın (giriş bilgileri hâlâ ortam değişkenlerinde olmalı):

```bash
uv run aegis replay reports/<koşu dizini> --until F-000N --config test-targets/android/AegisTarget/aegis_setup_flows.yaml
```

Araç uygulamayı sıfırlar, giriş yapar ve yalnızca o bulguya giden adımları oynatır.

## Emülatör olmadan

Aracın nasıl çalıştığını sahte bir uygulama modeliyle görebilirsiniz; Android SDK gerekmez:

```bash
uv run aegis run --platform fake --artifact tests/fixtures/fake_apps/notes.yaml --duration 60
```

Sıradaki adım: [kendi uygulamanızla ilk koşu](02-ilk-kosu.md).
