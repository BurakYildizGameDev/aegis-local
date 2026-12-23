# iOS uygulamaları

| Ne yapmak istiyorsunuz? | Ne gerekir? |
|---|---|
| IPA'yı çalıştırmadan incelemek | Hiçbir şey; Windows ve Linux'ta da çalışır → [Statik analiz](05-statik-analiz.md) |
| Uygulamayı açıp denemek | macOS, Xcode ve bir iOS simülatör çalışma zamanı |

**Gerçek iPhone desteklenmez.** Telefon ya da App Store için derlenmiş IPA simülatörde açılmaz; uygulamanın simülatör
derlemesi (`.app` klasörü) gerekir. Mac'iniz yoksa GitHub'ın macOS makineleri kullanılabilir.

## Hazırlık

```bash
aegis doctor --platform ios
```

Eksik olanı ve nasıl tamamlanacağını yazar. Ekranı okumak için Appium'un hazır WebDriverAgent'ı bir kez indirilir;
komutunu `doctor` gösterir.

Uygulamanın simülatör derlemesi:

```bash
xcodebuild -scheme Uygulamam -sdk iphonesimulator -derivedDataPath build
# → build/Build/Products/Debug-iphonesimulator/Uygulamam.app
```

## Koşu

```bash
aegis run --platform ios --artifact build/Build/Products/Debug-iphonesimulator/Uygulamam.app --duration 600
```

- Araç kendi simülatörünü açar ve sonunda siler; sizinkilere dokunmaz. Hazırlık birkaç dakika sürer.
- Yeni açılan simülatör ilk dakikalarda yavaştır. Açık bir simülatörde denemek hazırlığı kısaltır, koşuyu hızlandırır: `platform.ios.simulator` ayarına UDID'sini yazın. Uygulama koşu sonunda
  o simülatörden **verisiyle birlikte kaldırılır**; anahtarlık da sıfırlanır.
- Konum, fotoğraf gibi izinler uygulama açılmadan verilir (`platform.ios.grant_permissions`).

## Neler aranır?

Çökme, bellek hatası, donma, parolanın ve girilen metinlerin günlüğe ya da uygulamanın dosyalarına yazılması, bellek artışı,
form hataları ve IPA kuralları.

## Sınırlar

- Ağ trafiği yakalanmaz (`--enable-proxy` çalışmaz), uzak ajan kullanılamaz.
- Bellek hatasının raporunu macOS geç yazar; koşu bunun için her seferinde en çok 90 sn bekler
  (`platform.ios.crash_report_wait_s`).
- Keşif Android ve Windows'tan yavaştır: GitHub'ın Mac'inde saniyede 0,1–0,5 eylem ölçüldü. Süreyi uzun tutun (en az 10 dk).
- 2000 karakterden uzun metin denenmez (`platform.ios.max_text_chars`).
- Araç zorla kapatılırsa simülatörü kalır; `aegis doctor --platform ios` adını ve silme komutunu gösterir.
