# 0062 — Oyunlarda iki parmakla dokunma: denendi, eklenmedi

| Alan | Değer |
|---|---|
| **Durum** | Reddedildi |
| **Tarih** | 2026-12-26 |
| **Faz** | 22c |
| **İlgili** | ADR 0056 (görüntüyle gezinme), ADR 0059 (sürükleme ve basılı tutma) |

## Bağlam

Araç oyunlarda tek parmakla dokunur. Bir elle yürüyüp diğeriyle zıplanan oyunda bazı ekranlara ulaşamayabilir. Android
keşfine beş iki parmaklı hareket eklenip ölçüldü: iki yönde yürürken zıplama, iki kenara basma, yakınlaştırma ve
uzaklaştırma. Hareketler görünen düğmelerden ve geri dönüşten sonra denendi. İki parmağın oyuna aynı anda ulaştığı test
oyununun kendi kaydıyla doğrulandı (yaklaşık 1,1 sn basılı).

Ölçüm: 9 gerçek zamanlı oyun, 3 tohum, 10'ar dakika, yalnız uçak modunda (51859388946 ve 51864339278).

| 27'şer koşu | Tek parmak | İki parmak | Aynı yerlere, parmaklar sırayla |
|---|---|---|---|
| Görülen ekran | 259 | 294 | 272 |
| Tek parmağa göre koşu başına fark (± standart hata) | | +1,3 ± 0,8 | +0,5 ± 0,7 |
| Çökme | 6 | 6 | 5 |
| Bulgu | 137 | 137 | 135 |

- Üç tohumda da tek parmaktan çok ekran veren tek oyun The Prophecy'ydi: 29'a karşı 44. Parmaklar sırayla basınca 47
  ekran görüldü; kazanç iki parmaktan değil, basılan yerden ya da basılı tutmadan geliyor.
- İki parmak ile sırayla basma arasındaki fark koşu başına +0,8 ± 0,6 ekran: gürültüden ayrılmıyor.

## Karar

İki parmakla dokunma eklenmez. Deneyin kodu `deney/coklu-dokunma` dalındadır.

## Sonuçlar

- İki parmak isteyen oyun hamleleri sınanmaz. Ölçüm yararsız olduğunu kanıtlamaz: dokunulan yerler sabitti, oyunun kendi
  düğmelerine göre seçilmedi.
- İlk tur (51856277130), yatay oyunlarda kör dokunmaların %64'ünün ekran dışına düştüğünü gösterdi; #105'te düzeltildi.
- Yeniden denenecekse iki parmak, oyunun ekranda bulunan düğmelerine basmalı ve sırayla basan kolla karşılaştırılmalı.
