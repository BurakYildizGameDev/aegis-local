# 0078 — Ekransız emülatör `swangle` ile çizer

| Alan | Değer |
|---|---|
| **Durum** | Önerildi |
| **Tarih** | 2026-12-29 |
| **Faz** | 26t |

## Bağlam

Gerçek uygulama turlarının 1162 koşusundan 19'unda emülatör koşu sırasında kayboldu. Hep aynı uygulamalarda oluyordu
ve günlükte neden yazmıyordu. Emülatörün çıkış kodu kaydedilince bellek hatası (139, `Segmentation fault`) görüldü.

## Ölçüm

Beş uygulama, uçak modunda, Android 14, ayar başına bir koşu:

| Uygulama | `swiftshader_indirect` (52402733077) | `swangle_indirect` (52402744085) |
|---|---|---|
| Boop | çöktü, 2 aksiyon | bitti, 267 aksiyon |
| DSub2000 | çöktü, 81 | bitti, 392 |
| Grit | çöktü, 1 | bitti, 263 |
| HexSweeper | çöktü, 79 | bitti, 364 |
| Shelf | çöktü, 286 | bitti, 347 |

## Karar

CI emülatörü ve aracın ekransız başlattığı emülatör `-gpu swangle_indirect` ile açılır. Pencereli emülatör ve
kullanıcının kendi açtığı emülatör değişmez.

## Sonuçlar

- Çöken emülatörün hatası bu projede değil; ayar yalnız o yoldan kaçınır.
- Kare sayan kurallar (donma, siyah ekran) başka bir çizim yolundan ölçer. Cihaz testleri bütün API sürümlerinde
  yeniden koşulur.
