# 0058 — Donmuş oyun görüntüsü; kare hızı kuralı neden yok

| Alan | Değer |
|---|---|
| **Durum** | Önerildi |
| **Tarih** | 2026-12-24 |
| **Faz** | 22b |
| **İlgili** | ADR 0057 (boş ekran), ADR 0020 (`UX-STUCK-001`) |

## Bağlam

Oyunda çizim durursa ekran son karede kalır; uygulama çökmez, ANR de gelmeyebilir. `UX-STUCK-001` ağaçsız ekranlarda karar
vermez. Hangi ölçümün güvenilir olduğu deneyle belirlendi (`deney/kare`, koşu 51641409674; Shattered Pixel Dungeon, Unciv
ve 2048; API 30 ve 34; oyun `SIGSTOP` ile donduruldu):

| Ölçüm | Sürekli çizen oyun | Dondurulunca | Dokununca çizen oyun (Unciv) |
|---|---|---|---|
| `SurfaceFlinger --latency` | saniyede 6-32 kare, hiç 0 yok | hep 0 | boşta 0, dokununca 1-2 |
| `gfxinfo` | hep 0 | 0 | 0 |
| Art arda iki ekran görüntüsü | bazı ekranlarda hiç değişmiyor | değişmiyor | değişmiyor |

## Karar

1. Kareler oyunun kendi yüzeyinden sayılır; yalnız ağaçsız ekranda, bellek ölçümüyle aynı anda.
2. `UX-FREEZE-001` (MEDIUM, POSSIBLE): art arda 4 ölçümde saniyede en az 5 kare çizdiği görülen ekran, en az 3 ölçüm ve 10 sn
   boyunca hiç yeni kare üretmezse bildirilir. Araya diyalog, başka pencere, yeni süreç ya da okunamayan ölçüm girerse
   sayım baştan başlar. Son 30 sn'de çökme, ANR ya da süreç ölümü varsa bildirilmez.
   Donunca dokunuşlar da etkisiz kalır ve takılma kurtarması oyunu yaklaşık 8 sn'de yeniden başlatır; bilerek donan
   oyunda (koşu 51650502367) kural bu yüzden hiç tetiklenmedi. Artık kurtarmadan önce, sürekli çizdiği görülmüş
   ekranda kareler en çok 5 kez, 5 sn arayla yeniden ölçülür. Oyun hâlâ çiziyorsa ikinci ölçümde bırakılır.
   Bu değişiklikle aynı oyunda donma bulundu, sağlam sürümde uyarı çıkmadı (koşu 51653375527).
3. **Kare hızı düşüşü için kural yazılmaz.** Emülatör yazılımla çiziyor; aynı oyun hiçbir sorun yokken saniyede 7 ile 31 kare
   arasında gidip geldi. Eşik ne olursa olsun yanlış alarm üretirdi. Ölçülen değer telemetriye (`surface_fps`) yazılır.

## Sonuçlar

- Yalnız dokununca çizen oyunun donması bulunmaz.
- Arka plandan dönünce yüzey yenilenir ve sayım baştan başlar; dönüşte donan oyun ancak tek renk kaldıysa bulunur (ADR 0057).
- Duraklatınca çizmeyi bırakan oyun yanlış alarm üretebilir; bu yüzden "olası". Oran 22d turunda ölçülecek.
