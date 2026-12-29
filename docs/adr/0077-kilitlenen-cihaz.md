# 0077 — Kilitlenen cihazda koşu yarıda kalmış sayılır

| Alan | Değer |
|---|---|
| **Durum** | Önerildi |
| **Tarih** | 2026-12-29 |
| **Faz** | 26r |

## Bağlam

Sürüm koşularından birinde (52392965057, tohum 1) Android üçüncü dakikada kilitlendi. `adb` çalışıyordu ama `am start`
her seferinde 60 saniyede zaman aşımına uğruyordu. Araç kalan sürede dokuz kurtarma denedi. Kurtarma sınırı deneme
sayısına bakar (15), süre ondan önce doldu. Koşu "süre doldu" nedeniyle ve 0 çıkış koduyla bitti, bilinen hataların
%25'ini buldu. Raporda cihazın kilitlendiği yazmıyordu.

## Karar

Uygulama hiç görülmeden en az 3 kurtarma zaman aşımına uğradıysa ve ilkinden beri 180 saniye geçtiyse koşu
`driver_unresponsive` ile biter: çıkış kodu 2, raporda "yarıda kaldı" notu. Kısa donmalar kendiliğinden geçtiği için
yalnız sayıya bakılmaz.

Komutu düşen kurtarma "uygulama kendiliğinden kapandı" sayımına girmez.

## Ölçüm

2129 koşu kaydında art arda birden çok başarısız kurtarma üç koşuda var. Zaman aşımı olan tek koşu yukarıdaki.

## Sonuçlar

- Emülatör yeniden başlatılmaz; kalan süre kullanılmaz ama sonuç da temiz görünmez.
- Kilitlenmenin nedeni bilinmiyor.
