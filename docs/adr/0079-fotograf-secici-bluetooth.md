# 0079 — Fotoğraf seçiciden ve Bluetooth sorusundan geçme

| Alan | Değer |
|---|---|
| **Durum** | Önerildi |
| **Tarih** | 2026-12-29 |
| **Faz** | 26u |
| **İlgili** | ADR 0054 (dosya seçici), TDD-2 §6.10 |

## Bağlam

372 gerçek uygulama kaydında araç iki sistem penceresinden hep geri döndü:

| Pencere | Uygulama | Geri dönüş |
|---|---|---|
| Fotoğraf seçici (Android 13+, `providers.media.module`) | 17 | 78 |
| "Uygulama Bluetooth'u açmak istiyor" (Ayarlar) | 6 | 174 |

Arkalarındaki ekranlar hiç görülmedi.

## Karar

1. **Fotoğraf seçici**, dosya seçicinin kurallarıyla geçilir: açılışlar sırayla tamamlanır ve iptal edilir, sınırlar
   ortaktır, telefonda hep iptal edilir. İlk dokunuş fotoğrafadır; çoklu seçimde ardından "Ekle" (`button_add`) gelir.
   Fotoğraf, uzun basılabilen kimliksiz öğedir; açıklaması cihazın dilinde olduğu için kullanılmaz.
2. **Bluetooth sorusu** emülatörde izin politikasına (`permission_dialog_policy`) göre yanıtlanır, telefonda hep
   reddedilir. Açılan Bluetooth cihaz koruma kaydına yazılır ve koşu sonunda kapatılır.
   Ayarlar'ın diğer sayfaları pencere sayılmaz: mesajda "Bluetooth" geçmeli ve iki yanıt düğmesi de bulunmalıdır.

## Sonuçlar

- Android 16'da seçici ayrı bir uygulamadır (`com.google.android.photopicker`) ve öğelerinin kimliği yoktur. Seçimden
  sonra fotoğrafların ardından gelen alt çubuğun son düğmesi ("Bitti") kullanılır.
- Yapı Android 13, 14, 15 ve 16 emülatörlerinin gerçek ekranlarından alındı (koşu 52410369603). Seçici Android 13'te
  yalnız fotoğraf isteyen çağrıda çıkıyor; genel dosya isteği orada dosya seçiciyi açıyor.
- Medya silme ve değiştirme onayları aynı pakettedir; onlar onaylanmaz, geri dönülür.
- Pil iyileştirmesi sorusu (13 uygulama, 45 geri dönüş) bu karara girmedi: gerçek ekranı henüz alınamadı.
