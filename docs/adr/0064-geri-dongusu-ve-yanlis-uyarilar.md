# 0064 — Uygulamayı kapatan geri tuşu ve kör turun iki yanlış uyarısı

| Alan | Değer |
|---|---|
| **Durum** | Önerildi |
| **Tarih** | 2026-12-26 |
| **Faz** | 23d |
| **İlgili** | ADR 0039 (BACK tuzağı), ADR 0063 |

## Bağlam

- 2 saatlik Windows koşusunda (51891176090) araç ana pencereyi 1327 kez "geri" ile kapatıp yeniden açtı: 10.745 eylemin %12'si.
  Aynı ekranda art arda 40 eylem yapılınca motor stratejiye sormadan BACK gönderiyor. BACK uygulamayı kapatıyor, uygulama
  aynı ekranda açılıyor, sayaç sıfırlanmıyor.
- Dördüncü kör turda (51891151545) 22 uyarının ikisi yanlıştı. Biri, yedek yükledikten sonra kendini ProcessPhoenix
  kitaplığıyla yeniden başlatan uygulamaydı: ana süreci uygulamanın `:phoenix` süreci kapatır. Öteki, "An error occurred
  during a Git operation" başlığının altında nedenini ("Git URL is not set.") yazan bir diyalogdu.

## Karar

1. Ekran sınırı dolduğunda BACK bu ekranda daha önce uygulamadan çıkardıysa gönderilmez; ADR 0039'daki gibi denenmemiş ya da
   ekranı en sık değiştiren aday seçilir. Aday yoksa eskisi gibi BACK yapılır.
2. Süreci uygulamanın kendi süreçlerinden biri kapattıysa (`Sending signal … SIG: 9`) `STAB-DEATH-001` üretilmez. Yabancı
   bir sürecin öldürmesi bildirilmeye devam eder.
3. Genel hata başlığının yanında kısa ve açık bir neden cümlesi varsa ("… is not set.", "… is required.")
   `UX-ERRDLG-001` üretilmez. Ham istisna metni yine bildirilir.

## Sonuçlar

- Neden cümlesi yalnızca İngilizce ve Türkçe aranır, birkaç kalıpla sınırlıdır.
- Kör turun oranı (%9) bu düzeltmelerden öncesine aittir.
