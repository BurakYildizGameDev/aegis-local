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
5. Ekranda aynı sınıftan ve eş boylu (2 piksel payla) en az 28 öğe varsa bunlar takvim ya da oyun tahtasıdır, sayılmaz. Seçilemeyen
   günler de sayıya girer. Boyutu ekrana sığması gereken kutu sayısı belirler; tarih seçicisi çoğu zaman Android'in kendisidir.
6. `search_close_btn` sayılmaz: androidx `SearchView`'un kendi düğmesidir. Ekranın yan kenarına değen ve eninden uzun öğe de
   sayılmaz, bir bölümü ekranın dışındadır.
7. Aynı ekranda en az iki kez küçük görüldü ve hiç yeterince büyük görülmedi. Benzer öğeler tek kümede yazılır.

Sayma ve kümeleme ADR 0094 ile ortaktır (`engine.tap_watch`). Kesinleşen öğenin çerçeveli görüntüsü alınır (en çok 6).

## Ölçüm

Önce tek kenarı kısa olan her öğe sayılıyordu. 24 gerçek uygulamanın (koşu 52884607008) 18'inde bulgu çıktı, birinde 47 küme;
çoğu tam genişlikte satır ve Android'in hazır düğmeleriydi. İki kenar koşulu bulguyu 8 uygulamaya indirdi; kalanlar 24-40 dp'lik
simge düğmeleri ve tuşlardır.

İki kenar koşuluyla 201 uygulama koştu (koşu 52895475448, 52895758065, 52895758761, 52895758518, 52895758356): 69 uygulamada bulgu,
155 çerçeveli görüntü. Çoğu gerçekten küçük simge düğmesiydi. En sık gürültü tarih seçicisinin günleri, satranç tahtası ve arama
temizleme düğmesiydi; 5 ve 6. maddeler bundan geldi.

## Sınırlar

- Yalnız bir kenarı kısa olan öğe önerinin altında kalsa da bildirilmez.
- Kutuları eş boylu olmayan ya da tek hafta gösteren takvim ızgara sayılmaz, günleri bildirilir (persiancalendar, koşu 53000707951).
- 28 ve daha çok eş boylu düğmesi olan tuş takımı ya da renk paleti de ızgara sayılır ve kaçar.
- Görünüm tabanlı uygulamada `TouchDelegate` ile genişletilen alan ağaçta görünmez; bulgu yanlış olabilir.
- Bu tek bir kuraldır, erişilebilirlik mevzuatına uygunluğu göstermez.

Bilerek konan hata (X17, 32 dp, AegisTarget "Profil" ekranı): sürüm matrisinde 3/3 (koşu 53014239310), 56 dp'lik komşu düğme
bildirilmedi.
