# 0094 — Adı olmayan düğmeler bildirilir

| Alan | Değer |
|---|---|
| **Durum** | Önerildi |
| **Tarih** | 2026-12-31 |
| **Faz** | 30 |
| **İlgili** | ADR 0047 (ağaç kalitesi ölçüsü) |

## Bağlam

Ekran okuyucu kullanan kişi, metni ve açıklaması olmayan bir düğmenin ne yaptığını öğrenemez. Araç ekran ağacını zaten
okuyor, ama bu eksiği bildirmiyordu. Ağaçta satırın yazısı ayrı bir öğedir: yalnız düğmenin kendi metnine bakan bir kural
Compose düğmelerinin çoğuna yanlışlıkla "adsız" der.

## Karar

`UX-A11Y-001` (LOW, LIKELY) yalnız Android'de, koşu sonunda ve uygulama başına tek bulgu olarak bildirilir. Öğe şu koşulların
hepsini sağlamalıdır:

1. Dokunulabilir ve etkin; yazı alanı, onay kutusu, anahtar ya da kaydırılan liste değil. Boş metin alanı da sayılmaz: içeriği o an boştur.
2. Kendi metni, açıklaması ve ipucu yok. İçinde ya da sınırlarının içinde yazısı olan başka öğe de yok.
3. Kısa kenarı en az 24 piksel ve ekranın dörtte birinden küçük: menü arkasındaki karartma düğme sayılmaz.
4. Web içeriğinde değil; ekranın ya da kaydırılan alanın kenarında kırpılmamış. Kırpılan satırın yazısı görünmeyen
   kısımda kalmış olabilir.
5. Resim düğmesi (`ImageButton`, `ImageView`) ya da `resource-id`'li `Button` değilse kısa kenarı en az 48 piksel, uzun kenarı
   kısa kenarının en çok iki katı. Böyle öğelerin yazısı alt öğede durur; yer yetmeyince düğme ezilir ya da kesilir ve
   yazı ağaçtan da düşer. Bu öğelerden ekranın yan kenarına değen ve eninden uzun olan da sayılmaz: bir bölümü ekranın dışındadır.
6. Aynı ekranda en az iki kez adsız görüldü ve hiç adıyla görülmedi: yüklenirken okunan ağaçta yazı eksik olabilir.

Aynı `resource-id`'yi taşıyan liste satırları tek öğe sayılır. Kimliği olmayan ve aynı kapta duran benzer düğmeler (tuş
takımı, simge ızgarası) tek kümede, sayısıyla yazılır.

2, 3 ve 4. maddelerin kırpılma, boş metin ve boyut koşulları ilk turdan geldi (24 uygulama, koşu 52873889166): kenarda kalan
satırlar ve boş metin alanları yanlışlıkla bildirilmişti. 5. madde geniş listelerden geldi (koşu 52879151762,
52879160855, 52879169760, 52879179630): yazılı düğmeler yan çevrilmiş ekranda ve taşan iletişim kutularında adsız
sayılmıştı. Madde 517 kümenin 46'sını eler. Bedeli, geniş ve gerçekten adsız kutuların (takvim satırı, simgeli sekme)
bildirilmemesidir.

## Sonuçlar

- Rapor öğelerin penceresini, kimliğini ve ekrandaki yerini yazar; ilk 10'u açıklamada, ilk 20'si veride durur.
- Öğe kesinleştiği anda ekran görüntüsü alınır ve düğmeler kırmızı çerçeveyle işaretlenir (koşu başına en çok 6 görüntü).
- Dokunma alanı boyutu, yinelenen adlar ve renk karşıtlığı bu kararın dışında.
- Bulgu olmaması uygulamanın erişilebilir olduğunu göstermez; bulgu metni bunu söyler.

## Ölçüm

Daraltılmış kural 24 gerçek uygulamanın 14'ünde bulgu üretti (koşu 52878766178). 48 çerçeveli görüntüye elle bakıldı: işaretlenen
düğmeler gerçekten adsızdı. İki istisna var: lablog'da içi boş bir kayıt kartı işaretlendi (tartışmalı), freeotp ekran
görüntüsünü yasakladığı için doğrulanamadı.

Son hâli 201 uygulamada koştu (koşu 52895475448, 52895758065, 52895758761, 52895758518, 52895758356): 93 uygulamada bulgu,
270 çerçeveli görüntü. Büyük çoğunluğu gerçekten adsız düğmedir. Feeder'da ekranın yanında kesilen iki öğe yanlıştı; 5. maddenin
yan kenar koşulu bundan geldi. Kalan yanlışlar: yer darlığında ezilen ama oranı sınırın altında kalan yazılı düğmeler (wikipedia,
guessiron, zangbundel, pocketcheck). Sınırı daraltmak daha çok gerçek bulguyu (libresudoku, bloodpressure, saber) götürürdü.
Görüntü ağaçtan sonra alındığı için çerçeve bazen değişmiş ekranın üstüne düşer (malarm, mushotoku).

Bilerek konan hata (X16, AegisTarget "Profil" ekranı): sürüm matrisinde 3/3 (koşu 53014239310), adı olan komşu düğme bildirilmedi.
