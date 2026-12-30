# 0090 — Dokunulabilir öğe bildirmeyen ekrana ızgarayla dokunulur

| Alan | Değer |
|---|---|
| **Durum** | Önerildi |
| **Tarih** | 2026-12-30 |
| **Faz** | 28m |
| **İlgili** | ADR 0068 (kör ekran) |

## Bağlam

Bazı uygulamalar ekranını tek bir özel öğeye çizer. Sürücü bu öğeyi oyun yüzeyi sınıflarından biri olmadığı için
"ağaç var" sayar, ama ağaçta dokunulacak hiçbir şey yoktur. Keşif o zaman yalnız döndürür, geri gider ve basılı tutar.

422 kayıtlık gerçek uygulama turunda 56 uygulamada böyle ekranlara 1385 karar verildi. Bir iskambil oyununda 293 keşif
aksiyonunun hiçbiri dokunuş değildi; oyun hiç oynanmadı.

## Karar

1. Hedef uygulamanın ekranında dokunma, yazma ya da kaydırma adayı yoksa, öteki adaylar doyduktan ve ulaşılabilen
   denenmemiş iş bittikten sonra koordinat ızgarası kullanılır.
2. Ekranda yazı yoksa (çizilmiş yüzey) ızgara sürer. Yazı varsa ("Hakkında" sayfası gibi) her hücreye bir kez dokunulur.
3. Izgara dokunuşunun etkisi ağaçta görünmeyebilir. Ağacı olan ekranda etkisiz görünen ızgara dokunuşu donukluk sayacını
   artırmaz ve seri `UX-STUCK-001` kanıtı sayılmaz.

## Sonuçlar

- Böyle oyunlarda çökme ve donma artık dokunarak aranır.
- Yazılı durağan sayfada en çok bir ızgara turu harcanır; yalnız yapılacak başka iş kalmadığında.
