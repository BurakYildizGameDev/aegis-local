# 2. İlk koşu

## En kısa yol

```bash
uv run aegis run --platform android --artifact uygulamam.apk --duration 300 --avd aegis34
```

AegisLocal şunları yapar:

1. APK'yı emülatöre kurar, izinleri verir ve animasyonları kapatır. Değiştirdiği cihaz ayarlarını koşu
   sonunda geri alır.
2. Uygulamayı başlatır ve ekranları keşfeder: henüz denenmemiş düğmelere önce basar, takılınca ya da
   uygulamadan çıkınca kendini kurtarır.
3. Formlara türüne uygun bozuk ve uç değerler girip gönderir. Girdiğine işaretli değerler (canary)
   karıştırır ve bunları sistem logunda, uygulama depolamasında arar.
4. Stres uygular: hızlı dokunma, işlem sırasında ekranı döndürme, arka plana alma, süreci öldürüp son
   görevlerden geri dönme.
5. Bulguları kanıtlarıyla birlikte raporlar.

### Birden çok APK'lı uygulamalar

`--artifact` şunları da kabul eder; `aegis static` için de geçerlidir:

| Dosya | Ne olur |
|---|---|
| `.apks`, `.xapk`, `.apkm` | Açılır, cihazın işlemcisine ve Android sürümüne uyan parçalar kurulur. `.xapk` içindeki OBB verisi kurulmaz |
| APK klasörü (`adb pull` ile alınan `base.apk` + `split_*.apk`) | Aynı seçim yapılır |
| `.aab` | bundletool ile tek APK'ya çevrilir. Java 17 ve [bundletool](https://github.com/google/bundletool/releases) gerekir: `.jar` yolunu `AEGIS_BUNDLETOOL` ortam değişkenine yazın |

Koşu bittiğinde terminalde bulgular listelenir ve rapor yolu yazılır:

```text
koşu bitti (budget_exhausted): 261 aksiyon, 7 bulgu, seed 11
  [high] F-0001 PRIV-LOG-001 ×1 — Parola sistem loguna yazılıyor (AegisLogin)
  ...
rapor: reports/com.ornek.app_20261210T195813/report.json
```

`reports/<paket>_<zaman>/report.html` dosyasını tarayıcıda açın. Sonraki belge bu dosyayı anlatıyor:
[Raporu okumak](03-raporu-okumak.md).

## Modlar ve süre

| Mod | Ne zaman | Faz dağılımı (keşif / fuzz / stres) |
|---|---|---|
| `quick` | hızlı bir duman testi, 2 dk | %70 / %30 / — |
| `standard` (varsayılan) | günlük kullanım | %40 / %35 / %15 |
| `aggressive` | sürüm öncesi, daha çok stres | %25 / %35 / %25 |

`--duration` toplam süredir (saniye). İlk denemede 300 sn yeterlidir; derin hatalar için 1800 sn önerilir.
Aynı hatayı tekrar görmek isterseniz `--seed` verin: aynı tohum aynı aksiyon sırasını üretir.

## Giriş gerektiren uygulamalar

Uygulama açılışta giriş istiyorsa, AegisLocal'a nasıl giriş yapacağını bir **setup flow** ile anlatın.
Örnek dosya: `test-targets/android/AegisTarget/aegis_setup_flows.yaml`.

```yaml
setup_flows:
  login:
    when: [after_launch, after_clear_data, after_reinstall]
    only_if: {element: {resource_id: "com.ornek.app:id/login_button"}}
    steps:
      - {action: input_text, locator: {resource_id: "com.ornek.app:id/email"}, value: "${env:TEST_EMAIL}"}
      - action: input_text
        locator: {resource_id: "com.ornek.app:id/password"}
        value: "${env:TEST_PASSWORD}"
        secret: true
      - {action: tap, locator: {resource_id: "com.ornek.app:id/login_button"}}
      - {expect: {element: {resource_id: "com.ornek.app:id/home"}, timeout_s: 15}}
```

```bash
TEST_EMAIL=test@ornek.com TEST_PASSWORD='...' \
  uv run aegis run --platform android --artifact uygulamam.apk --config giris.yaml --duration 600
```

`resource_id`, ekrandaki öğenin Android kimliğidir (ör. `com.ornek.app:id/login_button`). Android Studio'nun Layout
Inspector'ında `id` olarak görünür. Komutla bakmak için ekran açıkken `adb shell uiautomator dump /sdcard/ekran.xml` ve
`adb pull /sdcard/ekran.xml` çalıştırın; dosyadaki `resource-id` değerlerini kullanın.

- **`secret: true` olan değerler** olaylara ve rapora maskelenerek yazılır.
- AegisLocal bu değerleri ayrıca **izler**: parolanız loga ya da düz metin olarak diske düşerse bu
  bir bulgu olur.

## Daha çok bulgu için

- **Debuggable APK kullanın** (`debug` derlemesi). Uygulama depolaması (SharedPreferences, SQLite)
  yalnızca debuggable APK'da okunabilir. Değilse "parola diske düz yazılıyor" sınıfı hatalar aranmaz;
  rapor bunu sınırlamalarda söyler.
- **Süreyi artırın.** Keşfedilen ekran sayısı ve stres senaryoları süreyle artar.
- **Farklı tohumlarla tekrarlayın.** Bazı hatalar belirli bir aksiyon sırası ister.

## Çıkış kodları (CI için)

| Kod | Anlamı |
|---|---|
| 0 | `--fail-on` eşiğinin (varsayılan `high`) üstünde bulgu yok |
| 1 | eşik üstü bulgu var |
| 2 | araç hatası ya da cihaz koşu sırasında koptu (eşik üstü bulgu varsa 1) |
| 3 | geçersiz yapılandırma |
| 4 | ortam hazır değil (`aegis doctor` blocker) |
| 130 | Ctrl+C ile kesildi (rapor yine yazılır) |
