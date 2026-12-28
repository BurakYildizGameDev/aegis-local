# 0054 — Android dosya seçicisinden geçme

| Alan | Değer |
|---|---|
| **Durum** | Önerildi |
| **Tarih** | 2026-12-24 |
| **Faz** | A22 |
| **İlgili** | TDD-2 §6.10 (sistem diyalogları), ADR 0020 (kurtarma) |

## Bağlam

"Yeni kasa", "Dışa aktar", "Dosya ekle" gibi düğmeler sistemin dosya seçicisini (DocumentsUI) açar. Tasarım seçicide en
çok 3 eylem öngörüyordu, ama yalnız `com.android.documentsui` adı tanınıyordu. Google'ın sistem görüntülerinde paket
`com.google.android.documentsui`: seçici "yabancı uygulama" sayılıyor, araç her seferinde geri dönüyordu. 36 gerçek
uygulama koşusunda seçici 137 kez açıldı, hiçbirinde bir dosya seçilmedi. KeePassDX'te kasa oluşturulamadığı için 10
dakikada yalnız 21 ekran görüldü.

## Karar

1. **Yer.** Seçici, izin penceresi gibi sürücüde (`get_screen` içinde) geçilir; motor ve olay sözleşmesi değişmez. Her
   dokunuş `system_dialog` olayıdır (`dialog: documents_ui`, `choice`).
2. **Kural.** Ekrandan sonraki dokunuşu bulan saf fonksiyon (`file_picker.step`): etkin `button1` ("Kaydet", "Bu klasörü
   kullan", onay) → bas; etkin değilse ilk alt klasöre gir; `button1` yoksa boyutu yazan ilk dosyayı seç. Kimlikler
   Android 11, 14 ve 16 emülatörlerinden alınan gerçek dökümlerden çıkarıldı ve testlere eklendi.
   Dokunma uiautomator ile dosyanın adına yapılır: üç sürümde 12 denemenin 12'sinde dosya seçildi. `adb shell input
   tap` Android 11'de seçmiyor; simgeye dokunmak hiçbir sürümde seçmiyor.
3. **Tamamlama ve iptal sırayla.** Bir seçimden sonraki açılış iptal edilir, iptalden sonraki yeniden
   tamamlanır. Seçilecek dosya bulunamayan açılış sırayı değiştirmez (Faz 21o). İptal
   (`RESULT_CANCELED`) uygulamaların sık atladığı bir yol; önceden yalnız o deneniyordu.
4. **Yalnız emülatörde.** Fiziksel cihazda her açılış iptal edilir: kullanıcının dosyası test edilen uygulamaya verilmez,
   cihazına dosya yazılmaz.
5. **Sınırlar.** Açılış başına en çok 5 adım, koşu başına en çok 20 onay ya da dosya seçimi.

## Alternatifler

| Seçenek | Neden seçilmedi |
|---|---|
| Paket adını izinli listeye eklemek | Seçicide rastgele 3 dokunuş nadiren "Kaydet"e denk gelir |
| `Instrumentation` ile sonucu sahte döndürmek | Uygulamanın değiştirilmesini ister |
| Emülatöre örnek dosyalar koymak | Ayrı karar (sonradan ADR 0071 ile kondu); o gün uygulamanın kendi kaydettiği dosyalar açılabiliyor |

## Sonuçlar

- Kaydedilen dosyalar emülatörün paylaşılan deposunda kalır (koşu başına en çok 20).
- Fotoğraf seçici (Android 13+, ayrı bir paket) ve başka uygulamaların seçicileri geçilmez, eskisi gibi geri dönülür.
- `config.schema.json` değişmedi.
