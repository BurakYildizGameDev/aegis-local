# 0074 — Yana kayan sayfalar da kaydırılır

| Alan | Değer |
|---|---|
| **Durum** | Önerildi |
| **Tarih** | 2026-12-29 |
| **Faz** | 26k |
| **İlgili** | ADR 0039 (ekran sınırı) |

## Bağlam

Keşif kaydırılabilir her öğeyi yalnız aşağı kaydırıyordu. 372 uygulama kaydında `ViewPager` ve `HorizontalScrollView`
öğelerine 298 kez aşağı kaydırma denendi. Track & Graph'ın tanıtımı yana kayan sayfalardan oluşuyor; araç 164 kez aşağı
kaydırdı, hiçbiri ekranı değiştirmedi ve uygulamanın içine girilemedi.

Compose sayfaları ve ViewPager2 ağaçta yönünü bildirmiyor, yalnız "kaydırılabilir" görünüyor.

## Karar

1. `ViewPager` ve `HorizontalScrollView` doğrudan sağdaki içeriğe kaydırılır.
2. Öteki öğelerde aşağı kaydırma denendi ve içeriği hiç değiştirmediyse yana kaydırma da aday olur.
3. Yana kaydırma aynı öğede ayrı bir aksiyon sayılır. Aşağı kaydırmanın imzası değişmedi.

Kural `unvisited_first` stratejisindedir; birinci madde bütün stratejilerde geçerlidir.

## Ölçüm

Eski kod 52387974268, yeni kod 52387985613; uçak modunda, uygulama başına bir koşu (görülen ekran):

| Uygulama | Eski | Yeni |
|---|---|---|
| Track & Graph (2 koşu) | 2, 2 | 53, 51 |
| Markor | 50 | 51 |
| Battleship | 40 | 37 |
| Calculate | 24 | 21 |
| Nudge | 15 | 14 |
| BirthdayAdapter | 11 | 12 |
| NZ Tides | 9 | 9 |
| Device Watch | 8 | 11 |
| Quote Unquote | 5 | 3 |

## Sonuçlar

- Kazanç tanıtımı yana kayan uygulamada; ötekilerdeki farklar tek koşunun oynaması kadar.
- Yalnız sağa kaydırılır. Önceki sayfaya dönmek için sola kaydırma denenmez.
