# 0098 — Araç, başkasının seçtiği bilinen çökmelerde Monkey ile karşılaştırılır

| Alan | Değer |
|---|---|
| **Durum** | Önerildi |
| **Tarih** | 2027-01-01 |
| **Faz** | 35 |
| **İlgili** | ADR 0083 (önce yeni öğe), ADR 0091 (uygulamanın yakaladığı çökme) |

## Bağlam

Aracın bulma gücü bugüne kadar kendi ektiğimiz hatalarla ölçüldü. Ekilen hatayı da kuralı da aynı proje yazıyor; bu,
aracın yabancı bir uygulamadaki gerçek hatayı bulup bulamadığını göstermez. Themis, açık kaynak Android uygulamalarında
geliştiricilerin kritik saydığı çökmeleri, hatalı sürümün APK'sı ve çökme kaydıyla birlikte yayımlıyor.

## Karar

1. Ölçüm `themis.yml` iş akışında yapılır: 10 APK, 12 hata, 2 araç, 3 tohum, koşu başına 30 dakika.
2. Hatalar koşudan önce seçildi. Themis'in Android 10'da doğruladığı, ağ, giriş ve sistem ayarı istemeyen 14 hatadan
   ikisi çıkarıldı (Markor #264, AnkiDroid #10840): çökme kayıtları başka bir uygulamaya ait.
3. İki araç da Android 11 emülatöründe, aynı izinler ve dosyalarla, ağ kapalı çalışır. Monkey'in seçenekleri Themis'in
   betiğinden alındı.
4. Çökmeler iki araçta da telefonun günlüğünden sayılır, aracın kendi raporundan değil. Bilinen hata,
   Themis'teki çökme kaydından alınan iki parçalı imzayla tanınır. AegisLocal'da hatanın rapora girip girmediği ayrıca yazılır.
5. Her hatanın Android 11'de var olduğu ayrı bir turda, Themis'in betiği ya da kendi adımlarımızla denenir.
   Üretilemeyen hata listeden çıkarılmaz, tabloda öyle gösterilir.

## Ölçüm

Koşu 53032406595: 60 koşunun hepsi süresini doldurdu. Yeniden üretme: 53031051140, 53032258678, 53033165285.

| Hata | Uygulama | Android 11'de üretildi | AegisLocal | Rapora girdi | Monkey |
|---|---|---|---|---|---|
| #2647 | Amaze 3.6.1 | evet | 1/3 (9 dk) | 1/3 | 0/3 |
| #2736 | Amaze 3.6.1 (debug) | hayır | 0/3 | 0/3 | 0/3 |
| #3207 | Amaze 3.6.7 | hayır | 0/3 | 0/3 | 0/3 |
| #3333 | Amaze 3.7.0 | hayır | 0/3 | 0/3 | 0/3 |
| #8460 | AnkiDroid 2.15alpha39 | evet | 0/3 | 0/3 | 0/3 |
| #8972 | AnkiDroid 2.15.1 | evet | 0/3 | 0/3 | 0/3 |
| #8973 | AnkiDroid 2.15.1 | evet | 0/3 | 0/3 | 0/3 |
| #9164 | AnkiDroid 2.16alpha2 | evet | 0/3 | 0/3 | 1/3 (25 dk) |
| #9914 | AnkiDroid 2.16alpha33 | evet | 3/3 (4 dk) | 3/3 | 3/3 (5 dk) |
| #10687 | AnkiDroid 2.16alpha54 | evet | 0/3 | 0/3 | 0/3 |
| #744 | MyExpenses r454 | evet | 0/3 | 0/3 | 0/3 |
| #825 | MyExpenses r454 | evet | 0/3 | 0/3 | 0/3 |

Süre, bulan koşuların ortancasıdır.

**Bilinen hatalarda iki araç eşit:** ikisi de 12 hatadan 2'sini buldu (üretilebilen 9 hatanın 2'si), ikisi de 36 denemenin
4'ünde. Bu ölçüm AegisLocal'ın bilinen hatayı Monkey'den iyi bulduğunu göstermez.

Listede olmayanlar da sayılınca, uygulama başına benzersiz çökmeler:

| | AegisLocal | Monkey |
|---|---|---|
| Ekranda gezerken | 19 | 12 |
| Dışa açık bileşen açarken | 32 | denemez |
| Toplam | 51 | 12 |

- 51 çökmenin 50'si rapora girdi.
- Bileşen çökmeleri ayrı okunmalı. Bunları başka bir uygulamanın göndereceği bozuk ya da eksik istek çıkarır, sıradan
  kullanıcı çoğunu görmez.
- Aynı uygulamanın birkaç sürümü listede. Sürümler arasında yinelenen çökme her sürümde yeniden sayıldı.
- Monkey'in 12 çökmesinden 4'ü aynı kütüphane hatası (açık menüde yön tuşu).

## Neden kaçtı

- **Tuşlar:** #9164 kart ekranında ses tuşuna basılınca çıkıyor. AegisLocal o ekrana üç koşuda da ulaştı ama ses ve yön
  tuşlarına hiç basmıyor. Monkey'in dört menü çökmesi de bu yüzden AegisLocal'da yok.
- **Uzun adım dizileri:** AegisLocal #744'te şablon, #825'te kategori ekranına üç koşuda da ulaştı. Hatalar orada
  belirli bir kaydı oluşturup ona basılı tutmayı ve ardından belirli bir seçimi istiyor.
- **Rapora girmeyen çökme:** MyExpenses istisnayı kendi yakalıyor ve hep aynı çökme penceresini açıyor. ADR 0091
  pencereyi yalnız ilk görüldüğünde inceliyor; aynı pencereyle gelen ikinci, farklı çökme bildirilmedi.

#2736, #3207, #3333, #8460, #8972, #8973 ve #10687'nin neden kaçtığı tek tek incelenmedi.

## Sınırlar

- 12 hata ve 3 tohum küçük bir örnek; 1-2 hatalık fark rastlantı olabilir.
- Üç uygulama var, hepsi eski sürüm. Hatalar Android 10'da doğrulandı, ölçüm Android 11'de.
- Üretilemeyen üç hata Android 11'de hiç çıkmıyor olabilir; adımlarımız da yetersiz kalmış olabilir.
- Themis'te ölçülen öteki araçlar çalıştırılmadı.

## Sonuçlar

- Aracın bulma gücü için söylenecek söz bu tablodur; ekilen hatalardaki oran yabancı uygulamaya genellenmez.
- Sıradaki iyileştirme adayları: keşifte ses ve yön tuşları, aynı çökme penceresinde gelen ikinci çökme.
- İyileştirmeden sonra aynı liste yeniden koşulabilir, ama o zaman liste artık görülmüş sayılır; yeni bir iddia için
  görülmemiş hatalar gerekir.
