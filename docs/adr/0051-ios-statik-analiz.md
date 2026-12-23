# ADR 0051 — iOS statik analizi: IPA ve .app

- **Durum:** Kabul edildi
- **Tarih:** 2026-12-23
- **Faz:** 19a (Doküman 3; TDD-1 §12.4, §13.4)

## Bağlam

iOS'un ilk adımı uygulamayı çalıştırmadan incelemektir. Mac gerektirmez; Windows ve Linux'ta aynı sonucu vermelidir.
TDD-1 Mach-O için `LIEF` önerir. Kuralların kullandığı alanlar azdır: başlık bayrakları, içe aktarılan semboller,
kitaplık adları, şifreleme bilgisi ve imzadaki yetkiler.

## Karar

### 1. Girdi
- `.ipa` (ZIP) ya da `.app` klasörü. Bellekte okunur, diske açılmaz; ortak arşiv denetimi (`check_zip_infos`) uygulanır.
  `Payload` içinde tam bir `.app` beklenir. Konumlar pakete göredir; iki girdi biçimi aynı parmak izini verir.
- Platform uzantıdan seçilir; `--platform ios` ile zorlanabilir. `aegis run` iOS'u desteklemez (Faz 19b).

### 2. Mach-O: kendi okuyucumuz
- `static/ios/macho.py`, `struct` ile yazılmıştır. Yerel derlenmiş bir bağımlılık eklenmez, bütün kurulumlarda çalışır.
- Çok mimarili dosyada her mimari denetlenir; dizgeler `arm64` parçasından alınır.
- Yetkiler ikilinin imzasından okunur; imza yoksa `embedded.mobileprovision` içindeki plist'ten. İmza doğrulanmaz.
  Profildeki aygıt kimlikleri ve sertifikalar rapora girmez.

### 3. Kurallar
`STATIC-IOS-001…014` (tablo: `docs/kullanim/05-statik-analiz.md`). TDD-1 §13.4'e ek olarak: ARC, riskli işlevler, eksik
izin açıklaması, `UIFileSharingEnabled`, `kSecAttrAccessibleAlways`. Yanlış alarmı azaltan seçimler:
- iOS 10 ve üstünde `NSAllowsArbitraryLoadsInWebContent`, `…ForMedia` ya da `NSAllowsLocalNetworking` anahtarı varsa sistem
  `NSAllowsArbitraryLoads`'u yok sayar; o durumda 001 üretilmez.
- Yerel adreslere (localhost, özel ağ, `.local`) tanınan ağ istisnası bulgu değildir.
- Swift ikilisinde yığın koruması ve ARC kuralı uygulanmaz.
- Simülatör derlemesinde yetki kuralları uygulanmaz: `get-task-allow` orada her zaman vardır.
- İkili kuralları paket başına tek bulgudur; etkilenen dosyalar açıklamada yazar.
- Swift, Flutter ve Hermes çalışma zamanı ikilileri incelenmez.

### 4. Sınırlar
- App Store şifrelemesi (`cryptid`) varsa koddaki dizgeler okunamaz; sınırlama yazılır ve sonuç kısmi sayılır.
- Kod akışı izlenmez: sembolün içe aktarılması kullanıldığını kanıtlamaz, bu yüzden o bulgular "olası"dır.

## Sonuçlar

- Birim testleri küçük Mach-O dosyalarını kendileri üretir. Gerçek derleyici ve imza aracıyla denetim GitHub'ın macOS
  makinesindedir (`ios-statik.yml`).
