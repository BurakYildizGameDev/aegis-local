# 0097 — Küçük dokunma alanları bildirilir

| Alan | Değer |
|---|---|
| **Durum** | Önerildi |
| **Tarih** | 2026-12-31 |
| **Faz** | 33 |
| **İlgili** | ADR 0094 (adı olmayan düğmeler) |

## Bağlam

Google dokunulan öğelerin en az 48×48 dp olmasını öneriyor. Araç ekran ağacından öğe boyutunu biliyor, ama ekran yoğunluğunu
okumadığı için dp'ye çeviremiyordu.

## Karar

`UX-A11Y-002` (LOW, LIKELY) yalnız Android'de, koşu sonunda ve uygulama başına tek bulgu olarak bildirilir.

1. Yoğunluk `wm density` çıktısından okunur (`DeviceInfo.density_dpi`); okunamazsa kural çalışmaz.
2. İki kenarı da 48 dp'den küçük, etkin ve dokunulabilir öğe sayılır; 1 piksel yuvarlama payı vardır. 8 dp'den incesi çizgi sayılır.
   Alçak ama geniş satır ve Android'in kendi 40×48 dp'lik menü düğmesi bildirilmez.
3. Onay kutusu, anahtar, yazı alanı, metin içi bağlantı, kaydırılan öğe, web içeriği ve kenarda kırpılan öğe sayılmaz.
4. Yeterince büyük, dokunulabilir bir üst öğenin içindeki öğe sayılmaz: dokunuşu üst öğe de alabilir.
5. Aynı ekranda en az iki kez küçük görüldü ve hiç yeterince büyük görülmedi. Benzer öğeler tek kümede yazılır.

Sayma ve kümeleme ADR 0094 ile ortaktır (`engine.tap_watch`). Kesinleşen öğenin çerçeveli görüntüsü alınır (en çok 6).

## Ölçüm

Önce tek kenarı kısa olan her öğe sayılıyordu. 24 gerçek uygulamanın (koşu 52884607008) 18'inde bulgu çıktı, birinde 47 küme;
çoğu tam genişlikte satır ve Android'in hazır düğmeleriydi. İki kenar koşulu bulguyu 8 uygulamaya indirdi; kalanlar 24-40 dp'lik
simge düğmeleri ve tuşlardır.

## Sınırlar

- Yalnız bir kenarı kısa olan öğe önerinin altında kalsa da bildirilmez.

- Görünüm tabanlı uygulamada `TouchDelegate` ile genişletilen alan ağaçta görünmez; bulgu yanlış olabilir.
- Bu tek bir kuraldır, erişilebilirlik mevzuatına uygunluğu göstermez.
