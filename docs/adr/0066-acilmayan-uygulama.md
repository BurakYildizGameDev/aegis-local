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

Kayıtta `am start` çıktısı yok. En olası açıklama: başka uygulamanın ekranı hedefin görevinin üstünde duruyor ve `am start`
yalnızca o görevi öne getiriyor. Kesin kanıt, düzeltmeyle yapılacak emülatör koşusundan gelecek.

Eski kayıtlar tarandığında aynı döngü iki uygulamada daha bulundu: `org.cryptomator.lite` (art arda 12 sonuçsuz başlatma) ve
`com.malarm` (6). İkisinde de koşunun son dakikasında olduğu için fark edilmemişti. Başka kayıtta kural devreye girmiyor.

## Karar

1. `am start` "görev öne getirildi" derse ve hedefin süreci yoksa görev temizlenerek (`--activity-clear-task`) bir kez daha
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
