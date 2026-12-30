# 0089 — Ağ kaosunda denenmemiş uç nokta önce gelir

| Alan | Değer |
|---|---|
| **Durum** | Önerildi |
| **Tarih** | 2026-12-30 |
| **Faz** | 28k |
| **İlgili** | ADR 0033 (ağ kaosu), ADR 0072 (elenen kaynak) |

## Bağlam

Kaos fazında sıranın yarısı uygulamayı yeniden açmaya ayrılır ve her denemenin ardından bir keşif aksiyonu yapılır.
Bitmeyen yüklenme (X13) dört tam koşunun 24 denemesinin beşinde bulunamadı. Üçünde arama isteği hiç gönderilmedi;
arama ekranı ana ekrandan tek dokunuş uzaktaydı. Birinde istek fazın bitmesine 12,5 saniye kala gitti ve 15 saniyelik
bekleme sığmadı. Beşincide faz 38 saniye sürdü ve arama 24,7. saniyede yapıldı.

Yaklaşık 50 saniyelik faz şunlara gitti:

- Açılışta gelen bozuk yanıt uygulamayı çökertti; aynı çökme iki üç kez yinelendi ve her biri kurtarmayla yaklaşık 8
  saniye aldı.
- Keşif adımları ana ekrandan uzaklaştırdı, sıradaki kaynağa yol kalmadı.

## Karar

1. Bulunulan ekrandan ulaşılabilen ve bu fazda hiç denenmemiş uç noktası olan kaynak öne geçer.
2. Böyle bir kaynak varken araya keşif aksiyonu girmez.
3. Bozuk açılış yanıtı uygulamayı bir kez çökerttiyse, böyle bir kaynak varken uygulama yeniden açılmaz.

Hepsi denendikten sonra eski sıra geçerlidir: açılış ve en az denenmiş kaynak dönüşümlü, aralarda keşif.

## Sonuçlar

- Kısa fazda daha çok farklı istek bozulur; aynı isteğin farklı bozulmaları daha geç denenir.
- Bir turda en çok 12 kaynağa yol aranır; ulaşılamayan kaynak sonraki turda arkaya geçer.
