# 0066 — Açılmayan uygulama için aynı komut tekrarlanmaz

| Alan | Değer |
|---|---|
| **Durum** | Önerildi |
| **Tarih** | 2026-12-27 |
| **Faz** | 24b |
| **İlgili** | ADR 0065, ADR 0039 |

## Bağlam

Dördüncü kör turda bir uygulama (Cairn) hiç keşfedilemedi. Uygulama açılışta Android'in Health Connect izin ekranını açıyor.
Süreci öldükten sonra araç 15 kez "başlat" dedi; her komut yaklaşık 0,1 saniyede döndü, uygulama ekrana gelmedi, çökme kaydı
da oluşmadı. Koşu 2. dakikada `max_recoveries` ile bitti.

Neden, emülatörde ölçüldü (52071667722, beş uygulama): hedefin görevinin üstünde başka bir uygulamanın ekranı duruyor
(Health Connect, VPN onayı, duvar kâğıdı seçici). Hedefin süreci ölse de o ekran görevde kalıyor. `am start` uygulamayı açmıyor,
"Activity not started, intent has been delivered to currently running top-most instance" yazıyor. 93 sonuçsuz açılışın
93'ünde bu uyarı vardı; uyarı olmayan 13 açılışın hepsinde uygulama açıldı. `force-stop` yabancı ekranı kaldırmadığı için
yalnızca yeniden başlatmak da yetmiyor (gece turu: Cairn, Intra, Yggdrasil ve iki duvar kâğıdı 12-13 yeniden başlatmadan sonra
durdu).

Eski kayıtlar tarandığında aynı döngü iki uygulamada daha bulundu: `org.cryptomator.lite` (art arda 12 sonuçsuz başlatma) ve
`com.malarm` (6). İkisinde de koşunun son dakikasında olduğu için fark edilmemişti. Başka kayıtta kural devreye girmiyor.

## Karar

1. `am start` "Activity not started" derse ve hedefin süreci yoksa görev temizlenerek (`--activity-clear-task`) bir kez daha
   başlatılır. Süreç yaşıyorsa hiçbir şey değişmez.
2. Uygulamayı ekrana getirmeyen üç kurtarmadan sonra "başlat" yerine "yeniden başlat" (durdur + başlat) kullanılır. Bu kural
   nedenden bağımsızdır ve üç platformda da geçerlidir.

## Alternatifler

| Seçenek | Neden seçilmedi |
|---|---|
| Her açılışta görevi temizlemek | Uygulamanın kaldığı yerden dönmesi hiç sınanmaz |
| İlk denemede yeniden başlatmak | Kendini kapatıp normal açılan uygulamalarda davranışı gereksiz değiştirir |

## Sonuçlar

- Açılışta gerçekten çöken uygulama etkilenmez: çökme döngüsü ayrı ele alınır.
- Veri silinmez.
