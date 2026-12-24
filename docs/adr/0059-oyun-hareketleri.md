# 0059 — Oyunlarda sürükleme ve basılı tutma: denendi, eklenmedi

| Alan | Değer |
|---|---|
| **Durum** | Reddedildi |
| **Tarih** | 2026-12-24 |
| **Faz** | 22c |
| **İlgili** | ADR 0056 (görüntüyle gezinme) |

## Bağlam

Araç ağaçsız ekranda yalnız dokunur; sürüklemeyle oynanan oyunun (ör. 2048) kendisi sınanmaz. Dört yöne sürükleme ve
bulunan yerlere basılı tutma keşfe eklenip ölçüldü. Ölçüt: hedef uygulamada görülen farklı ekran ve yeni bulgu.

| Deneme | Sürüklemesiz | Sürüklemeli |
|---|---|---|
| Düğmelerle aynı öncelik (51649635670; karşısında 51645459593), 6 koşu | 135 ekran | 122 ekran |
| Aynısı, hızlı sürükleme (51653850213), 6 koşu | 135 ekran | 113 ekran |
| Düğmelerden ve geri dönüşten sonra; yan yana, 2 tohum (51660082900 ve 51660073476), 12'şer koşu | 285 ekran | 253 ekran |

Üç denemede de ek çökme ya da görüntü bulgusu çıkmadı. Son denemedeki farkın çoğu tek bir Pixel Dungeon koşusundandır
(47'ye 13), yani zararlı olduğu da kanıtlanmadı.

## Karar

1. Sürükleme ve basılı tutma oyun keşfine eklenmez.
2. Turlarda görülen kusur düzeltilir: 0,3 sn'lik sürükleme yavaş cihazda 1,5-1,9 sn sürüyordu, adım sayısı artık cihazın
   hızına uyar.

## Sonuçlar

- 2048 gibi oyunlarda menüler ve yaşam döngüsü sınanır, oyunun kendisi sınanmaz.
- Yeniden denenecekse ölçüt ekran sayısı olmamalı: sürükleme aynı ekranda kalan hamledir. Oyunun hamleye tepki verip
  vermediğini ayırt eden bir ölçü gerekir.
