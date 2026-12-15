# Docker ve GitHub Actions

İmajın içinde Python, Android SDK, emülatör ve API 34 sistem imajı hazırdır; bilgisayara ayrıca bir şey kurulmaz.

**Gerekenler:** x86_64 Linux, Docker ve KVM (`ls -l /dev/kvm`). Docker Desktop (Windows, macOS) KVM sunmadığı sürece
emülatör çalışmaz; orada [doğrudan kurulum](../dev-setup-android.md) kullanın.

## Derlemek

```bash
git clone https://github.com/BurakYildizGameDev/aegis-local && cd aegis-local
docker build -t aegis-local -f docker/Dockerfile .
```

İmaj yayımlanmaz, çünkü Android SDK lisansı yeniden dağıtıma izin vermez. Derleyerek
[lisansı](https://developer.android.com/studio/terms) kabul etmiş olursunuz; imajı herkese açık bir depoya koymayın.

## Çalıştırmak

```bash
cd uygulamam
docker run --rm --device /dev/kvm -v "$PWD:/work" aegis-local \
  run --platform android --artifact app-debug.apk --mode quick --format html,junit
```

Çalışma klasörü `/work`'tür; raporlar `reports/` altına, klasörün sahibi adına yazılır. Emülatörü komut kendisi açar ve
kapatır. Her `docker run` temiz bir cihazla başlar.

| İhtiyaç | Nasıl |
|---|---|
| Giriş bilgileri | `-e UYGULAMA_PAROLA` (setup flow'da `${env:UYGULAMA_PAROLA}`) |
| Ağ yakalama (`--enable-proxy`) | `-v "$HOME/.aegis:/root/.aegis"`: uygulamaya gömdüğünüz CA her koşuda aynı kalmalı |
| Bilgisayarda çalışan sunucu | `--network host`; uygulama ona `10.0.2.2` ile ulaşır |
| Koşuyu durdurmak | `docker stop --time 120 <ad>`: rapor yazılır, çıkış kodu 130. Süre verilmezse Docker 10 sn sonra keser |

KVM yoksa komut 4 ile çıkar. Öteki kodlar: [CI'da kullanmak](09-ci.md).

## GitHub Actions

[docs/ornekler/github-actions.yml](../ornekler/github-actions.yml) dosyasını deponuza `.github/workflows/aegis.yml` olarak
kopyalayın. APK'yı derler, imajı kurar, `--mode quick --fail-on high` ile koşar, raporu ve SARIF'i yükler.

SARIF uyarıları dosya satırına değil APK'nın içindeki yola bağlanır: araç kaynak kodunu değil, derlenmiş uygulamayı görür.
