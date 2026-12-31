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
2. Kısa kenarı 48 dp'den küçük, etkin ve dokunulabilir öğe sayılır; 1 piksel yuvarlama payı vardır. 8 dp'den incesi çizgi sayılır.
3. Yazı alanı, metin içi bağlantı, kaydırılan öğe, web içeriği ve kenarda kırpılan öğe sayılmaz.
4. Yeterince büyük, dokunulabilir bir üst öğenin içindeki öğe sayılmaz: dokunuşu üst öğe de alabilir.
5. Aynı ekranda en az iki kez küçük görüldü ve hiç yeterince büyük görülmedi. Benzer öğeler tek kümede yazılır.

Sayma ve kümeleme ADR 0094 ile ortaktır (`engine.tap_watch`). Kesinleşen öğenin çerçeveli görüntüsü alınır (en çok 6).

## Sınırlar

- Görünüm tabanlı uygulamada `TouchDelegate` ile genişletilen alan ağaçta görünmez; bulgu yanlış olabilir.
- Bu tek bir kuraldır, erişilebilirlik mevzuatına uygunluğu göstermez.
