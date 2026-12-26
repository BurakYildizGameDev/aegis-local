# 0065 — Çıkışı olmayan ekranda uygulama yeniden başlatılır

| Alan | Değer |
|---|---|
| **Durum** | Önerildi |
| **Tarih** | 2026-12-27 |
| **Faz** | 24a |
| **İlgili** | ADR 0039 (BACK tuzağı), ADR 0064 |

## Bağlam

Dördüncü kör turda (51891151545) bir uygulamanın ayar ekranında BACK'in kapatmadığı bir diyalog açıldı. Diyalog ekranla aynı
kimlikteydi. Araç koşunun 6 dakikasını orada geçirdi: art arda 505 aksiyon, 441'i iki anahtara dokunma. Anahtarlar her
dokunuşta içeriği değiştirdiği için ekran donuk da sayılmadı.

47 uygulamanın birinde görüldü. Uzun süre aynı ekranda kalan öteki dört uygulamada ekrandan çıkış biliniyordu.

## Karar

Bir ekranda art arda ekran sınırının 3 katı aksiyon yapıldıysa (varsayılan 120) ve o ekrandan başka bir ekrana geçildiği hiç
görülmediyse uygulama yeniden başlatılır (`recovery`, `reason: trapped_screen`). Aynı ekran için en çok iki kez yapılır.

## Alternatifler

| Seçenek | Neden seçilmedi |
|---|---|
| BACK'i arada yeniden denemek | Kayıtta art arda üç BACK de ekrandan çıkarmadı |
| Diyalogu ayrı ekran saymak | Ekran kimliğini değiştirir; eski kayıtlarla karşılaştırma bozulur |

## Sonuçlar

- Bulgu üretilmez: kullanıcı diyaloğun düğmesiyle çıkabiliyor olabilir.
- Araç aynı ekrana yeniden girip bir kez daha takılabilir; ikinci yeniden başlatmadan sonra eskisi gibi davranır.
