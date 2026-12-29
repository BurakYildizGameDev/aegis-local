# 0082 — Deneyecek şeyi kalmayan faz erken biter

| Alan | Değer |
|---|---|
| **Durum** | Önerildi |
| **Tarih** | 2026-12-29 |
| **Faz** | 27a |
| **İlgili** | ADR 0026 (bileşen fazı), ADR 0039 (sızıntı denemesi) |

## Bağlam

Küçük uygulamalarda keşif bütün düğmeleri erken bitiriyor, sonra fazın sonuna kadar aynı birkaç aksiyonu yineliyordu.
487 gerçek uygulama kaydının 78'inde hem son yeni ekrandan hem son yeni aksiyondan sonra 45 saniyeden uzun süre
geçti; bu koşularda ortalama 94 saniye boşa gitti. Aynı kayıtlarda dakikada yazılan bulgu olayı: keşif 0,25, fuzz 0,62,
stres 0,53.

## Karar

1. Keşif ya da fuzz 60 saniye boyunca yeni ekran görmez ve yeni bir (ekran, aksiyon) çifti denemezse faz biter. Uzun
   koşuda eşik fazın yüzde 10'udur. Bu sürede en az 10 aksiyon yapılmış olmalıdır.
2. Kalan süre sonraki fazlara oranları korunarak dağıtılır. Koşunun toplam süresi değişmez.
3. Fuzz vakası her zaman yeni sayılır. Süren sızıntı denemesi kesilmez.
4. Devredilen süre olay günlüğüne `phase_exhausted` olarak yazılır.

## Sonuçlar

- Tek ekranlı uygulamada sürenin çoğu strese (döndürme, arka plan, süreç ölümü, bellek baskısı) geçer.
- Kendi kendine, 60 saniyeden geç değişen bir ekran keşifte görülmeyebilir; sonraki fazlarda yine görülür.
- Görüntüsü sürekli değişen oyunlarda her kare yeni ekran sayılabildiği için kural devreye girmeyebilir.
