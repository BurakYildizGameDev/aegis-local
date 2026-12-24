# 0057 — Boş kalan oyun ekranı

| Alan | Değer |
|---|---|
| **Durum** | Önerildi |
| **Tarih** | 2026-12-24 |
| **Faz** | 22b |
| **İlgili** | ADR 0056 (görüntüyle gezinme), ADR 0020 (`UX-STUCK-001`) |

## Bağlam

Oyunlarda sık görülen bir hata, arka plandan dönünce ya da ekran dönünce çizim yüzeyinin kaybolması ve ekranın siyah
kalmasıdır. Uygulama çökmediği için hiçbir kural bunu görmüyordu; `UX-STUCK-001` ağaçsız ekranlarda karar vermez.

## Karar

`UX-BLANK-001` (LOW, POSSIBLE), şu koşulların hepsi sağlanınca bir kez bildirilir:

1. Ekran ağaçsızdır ve durum/gezinme çubukları dışında tek renktir.
2. Aynı pencere bu koşuda daha önce içerik göstermiştir. Ekran görüntüsü yasaklı (`FLAG_SECURE`) pencere de siyah görünür,
   ama hiç içerik göstermez.
3. Boşluk en az 10 sn ve 5 aksiyon sürmüştür; yükleme ekranı bundan kısadır.
4. Son 30 sn'de çökme ya da ANR yoktur.

Boşluk, arka plana alma, döndürme ya da bellek uyarısından sonraki 15 sn içinde başladıysa başlıkta yazar.

## Sonuçlar

- Açılıştan beri siyah kalan oyun bulunmaz: yasaklı pencereden ayırt edilemez.
- 10 sn'den uzun süren tek renkli yükleme ekranı yanlış alarm olabilir; bu yüzden güven düzeyi "olası".
- Eşikler henüz gerçek oyunlarda ölçülmedi; 22d turunda ölçülecek.
- Donmuş görüntü ve kare hızı ayrı denetimlerdir.
