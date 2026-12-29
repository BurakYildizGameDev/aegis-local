# 0075 — Kaydırma ana ekran hareketinin alanından başlamaz

| Alan | Değer |
|---|---|
| **Durum** | Önerildi |
| **Tarih** | 2026-12-29 |
| **Faz** | 26o |
| **İlgili** | ADR 0070 (uygulamadan çıkaran düğme) |

## Bağlam

Ekranın altından yukarı çekilen parmak Android'de ana ekrana döner. Bu alan 32 dp, test cihazında 84 piksel. Araç,
kaydırılan öğenin alttan yüzde 10'undan başlıyordu; öğe ekranın altına uzanıyorsa parmak bu alana düşüyordu.

`deskclock` ilk ekranında "Later" ve "Now" düğmeleri kaydırınca görünüyor. Yatay ekranda kaydırma y = 1019'dan başladı,
uygulama kapandı ve kaydırma "uygulamadan çıkarıyor" diye elendi. Keşif 243 aksiyonla ilk ekranda kaldı (koşu 52392328143).

372 uygulama kaydında aynı durum: yatayda y = 1000 ve altından başlayan 48 kaydırmanın 32'si, dikeyde y = 2320 ve
altından başlayan 23 kaydırmanın 12'si ana ekrana döndü.

## Karar

Android'de yukarı çekiş, ekranın kısa kenarının yüzde 10'u kadar olan alt şeridin üstünden başlar (1080 pikselde 108).
Bitiş noktası değişmez. Öğe bütünüyle bu şeritteyse nokta olduğu gibi kalır.

## Sonuçlar

- Üç düğmeli gezinme kullanan cihazda da aynı sınır uygulanır; kaydırma biraz kısalır.
- Açıkça koordinat verilen kaydırmalar (`swipe`) değişmedi.
