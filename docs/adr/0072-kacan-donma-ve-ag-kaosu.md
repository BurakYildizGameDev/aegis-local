# 0072 — Ölçüm aralığına düşen donma bildirilir, elenen istek kaynağı ekranına gelinince kullanılır

| Alan | Değer |
|---|---|
| **Durum** | Önerildi |
| **Tarih** | 2026-12-28 |
| **Faz** | 26c |
| **İlgili** | ADR 0033 (ağ kaosu), ADR 0058 (`UX-FREEZE-001`) |

## Bağlam

28 Aralık gece koşularında bilerek konmuş iki hata birer kez bulunamadı. İkisinin de nedeni araçtaydı:

- **Donan oyun (API 35, koşu 52209503197):** ölçümler 80, 83, sonra tek kare gördü; donma iki ölçümün arasına düşmüştü.
  Kural bu ölçümü "sürekli çizmiyor" sayıp sayacını sıfırladı. Kurtarma öncesi ölçüm de aynı nedenle yapılmadı, oyun
  bildirim olmadan yeniden başlatıldı.
- **WT14 (Windows ARM, tohum 41, koşu 52209812011):** ağ kaosu fazında 79 aksiyon yapıldı, hiç istek gitmedi. İstek
  gönderttiği bilinen üç dokunuşa da yolu olmayan bir formdayken ikişer kez ulaşılamadı ve üçü elendi. Sayacı yalnız
  yeniden açılış sıfırlıyordu, açılış hakkı da bitmişti. Ana ekrana sonradan defalarca dönüldü, "Yenile"ye basılmadı.

## Karar

1. Sürekli çizim görüldükten sonraki ilk az kareli ölçüm sayacı bozmaz. Art arda ikincisi ya da sıfır kareden sonra geleni
   bozar. Kural ile kurtarma öncesi ölçüm aynı sayacı kullanır (`core.steady_drawing`).
   Ek (2026-12-29): tek yavaş ölçüm saniyede en az 1 kare gördüyse ve oyun toparlandıysa sayım baştan başlamaz. API 34'te
   (koşu 52387486146) 75, 27, 83, 35 kareden sonra donan oyun bu yüzden kaçmıştı. Yeni sayaç kare ölçülen 104 kayıtta
   uyarı üretmedi.
2. Elenen istek kaynağına gidilmez, ama düğmesi bulunulan ekrandaysa kullanılır.

## Ölçüm

- Önceki ve yeni donma kuralı yedi oyun turunun 92 kaydında yeniden çalıştırıldı. Kare ölçülen 33 kayıtta ikisi de hiç
  uyarı üretmedi.
- İki kaçırma birim testleriyle yeniden üretildi; testler önceki kodda düşüyor.

## Sonuçlar

- Çizimi durmadan önce bir ölçüm boyunca yavaşlayan ve sonra en az 10 saniye duran oyun da donmuş sayılır.
- Kaos fazında yolu bulunamayan kaynak, ekranına rastlanana kadar yine denenmez.
