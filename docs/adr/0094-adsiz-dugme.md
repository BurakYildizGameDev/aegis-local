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

1. Dokunulabilir ve etkin; yazı alanı, onay kutusu, anahtar ya da kaydırılan liste değil.
2. Kendi metni, açıklaması ve ipucu yok. İçinde ya da sınırlarının içinde yazısı olan başka öğe de yok.
3. Kısa kenarı en az 16 piksel ve ekranın dörtte birinden küçük: menü arkasındaki karartma düğme sayılmaz.
4. Web içeriğinde değil.
5. Aynı ekranda en az iki kez adsız görüldü ve hiç adıyla görülmedi: yüklenirken okunan ağaçta yazı eksik olabilir.

Aynı `resource-id`'yi taşıyan liste satırları tek öğe sayılır.

## Sonuçlar

- Rapor öğelerin penceresini, kimliğini ve ekrandaki yerini yazar; ilk 10'u açıklamada, ilk 20'si veride durur.
- Bulgu koşu sonunda üretildiği için ekran görüntüsü eklenmez.
- Dokunma alanı boyutu, yinelenen adlar ve renk karşıtlığı bu kararın dışında.
- Bulgu olmaması uygulamanın erişilebilir olduğunu göstermez; bulgu metni bunu söyler.
